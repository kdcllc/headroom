"""Main window: header bar, sidebar, category pages, action bar, clean flow."""

from __future__ import annotations

import shutil
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from gi.repository import Adw, Gio, GLib, Gtk, Pango

from ...application.ports import Backend, ConfigStore, RegistryView, UpdateSource
from ...application.session import CleanSession
from ...domain import paths
from ...domain.errors import HelperError
from ...domain.models import CleanPlan, CleanReport, ScanResult
from ...i18n import _, ngettext
from ...infrastructure.log import latest_log, read_log
from .category_view import CategoryPage
from .confirm import ask, confirm_clean, running_guard
from .largefiles_view import FinderPage
from .overview import OverviewPage
from .preview_dialog import PreviewDialog
from .progress_view import ProgressView, ResultView, trash_split
from .updates import UpdateController
from .util import Throttle, esc, fmt_size, icon_button, idle, show_error

CATEGORY_INFO = {
    "Code Editors": (
        "text-editor-symbolic",
        _("Code Editors"),
        _(
            "Caches of Cursor and the Visual Studio Code family. Settings, keybindings, snippets and the global state database are never touched."
        ),
    ),
    "Electron Apps": (
        "application-x-executable-symbolic",
        _("Electron Apps"),
        _("Chromium cache folders of Electron apps. Local Storage, IndexedDB, cookies and app data are never offered."),
    ),
    "Browsers": (
        "web-browser-symbolic",
        _("Browsers"),
        _("Browser caches only. History, cookies, sessions, passwords and profiles are never touched."),
    ),
    "Developer Caches": (
        "applications-engineering-symbolic",
        _("Developer Caches"),
        _("Package-manager and toolchain caches. The tool's own clean command is used when it is installed."),
    ),
    "User Caches": (
        "folder-symbolic",
        _("User Caches"),
        _("Thumbnails, shader and font caches, and other folders in ~/.cache."),
    ),
    "System": (
        "computer-symbolic",
        _("System"),
        _("Root-level items, cleaned by the system helper after one password prompt."),
    ),
    "Docker": (
        "network-server-symbolic",
        _("Docker"),
        _(
            "Docker build cache, images, containers and volumes via the docker CLI. /var/lib/docker is never touched directly."
        ),
    ),
    "Snaps & Flatpak": (
        "package-x-generic-symbolic",
        _("Snaps & Flatpak"),
        _("Disabled snap revisions and unused Flatpak runtimes."),
    ),
    "Trash & Desktop": (
        "user-trash-symbolic",
        _("Trash & Desktop"),
        _("Trash, session logs, recent-files list and desktop metadata."),
    ),
}
SIDEBAR = ["overview"] + list(CATEGORY_INFO) + ["downloads", "large", "junk"]
FINDER_INFO = {
    "downloads": ("folder-download-symbolic", _("Downloads")),
    "large": ("drive-harddisk-symbolic", _("Large Files")),
    "junk": ("folder-templates-symbolic", _("Project Junk")),
}


TOAST_SETTLE_MS = 300  # libadwaita 1.1 crashes on a toast dismissed before its overlay has really shown it


class WorkerBudget:
    """At most *limit* workers run at once across scan, size, delete and subprocess jobs."""

    def __init__(self, limit: int = 4):
        self.limit = limit
        self._sem = threading.BoundedSemaphore(limit)

    def acquire(self, n: int = 1) -> int:
        """Block for one slot, then take up to n-1 more that are free right now; returns the count."""
        self._sem.acquire()
        got = 1
        while got < n and self._sem.acquire(blocking=False):
            got += 1
        return got

    def release(self, n: int = 1) -> None:
        for _i in range(n):
            self._sem.release()


class MainWindow(Adw.ApplicationWindow):
    def __init__(
        self, app: Adw.Application, config: ConfigStore, backend: Backend, update_source: UpdateSource | None = None
    ):
        super().__init__(application=app, title=_("Headroom"))
        self.set_default_size(1150, 780)
        self.set_size_request(900, 600)
        self.config = config
        # all clean-flow state and rules live in the session; this window binds widgets to it
        self.session = CleanSession(backend, config)
        self._help_window = None
        # background work (scan, finders, clean); workers never touch GTK objects
        self.executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="headroom")
        self.budget = WorkerBudget(4)  # the scan pool draws from it too: no nested pool beyond 4
        self.scan_cancel = threading.Event()
        self.clean_cancel = threading.Event()
        self._return_page = "overview"

        self._toast_head: Adw.Toast | None = None
        self._toast_settling = False
        self._toast_live = False  # the overlay has had TOAST_SETTLE_MS to show the head toast
        self._toast_dismiss_asked = False
        self._toast_pending: list[Adw.Toast] = []
        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.toasts.set_child(outer)
        self.updater: UpdateController | None = (
            UpdateController(self, update_source) if update_source is not None else None
        )
        outer.append(self._build_header())
        if self.updater is not None:
            outer.append(self.updater.banner)

        self.leaflet = Adw.Leaflet(vexpand=True, can_navigate_back=True)
        self.leaflet.connect("notify::folded", self._on_folded)
        self.leaflet.connect("notify::visible-child", self._on_folded)
        outer.append(self.leaflet)
        self.sidebar_box = self._build_sidebar()
        self.leaflet.append(self.sidebar_box)
        sep = self.leaflet.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))
        sep.set_navigatable(False)
        self.content = Gtk.Stack(hexpand=True, transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.leaflet.append(self.content)
        self.leaflet.set_visible_child(self.content)

        self.overview = OverviewPage(self)
        self.content.add_named(self.overview, "overview")
        self.pages: dict[str, CategoryPage] = {}
        for cat, (_icon, label, desc) in CATEGORY_INFO.items():
            page = CategoryPage(self, label, desc)
            self.pages[cat] = page
            self.content.add_named(page, cat)
        if not self.helper_available:
            self.pages["System"].extra_header.append(Gtk.Image(icon_name="dialog-information-symbolic"))
            self.pages["System"].extra_header.set_tooltip_text(privileged_note())
        self.finders: dict[str, FinderPage] = {}
        for mode in ("downloads", "large", "junk"):
            fp = FinderPage(self, mode)
            self.finders[mode] = fp
            self.content.add_named(fp, mode)
        self.progress = ProgressView(on_cancel=self.clean_cancel.set)
        self.content.add_named(self.progress, "progress")
        self.result_view = ResultView(on_back=self._leave_result, on_view_log=self.view_log)
        self.content.add_named(self.result_view, "result")

        outer.append(self._build_action_bar())
        self._install_actions()
        self.update_totals()
        if self.updater is not None:
            self.updater.start()
        if self.config.get("first_run"):
            self.config.set("first_run", False)
            self._save_config()

    # ------------------------------------------------------------------ build
    # ------------------------------------------------------------ session state
    # Views and tests read the clean-flow state through the window; it lives in the session.
    @property
    def results(self) -> dict[str, ScanResult]:
        return self.session.results

    @property
    def selected(self) -> set[str]:
        return self.session.selected

    @selected.setter
    def selected(self, keys: set[str]) -> None:
        self.session.selected = set(keys)

    @property
    def running(self) -> dict[str, bool]:
        return self.session.running

    @property
    def scanning(self) -> bool:
        return self.session.scanning

    @property
    def cleaning(self) -> bool:
        return self.session.cleaning

    @property
    def scanned_once(self) -> bool:
        return self.session.scanned_once

    @property
    def policy(self) -> paths.SafetyPolicy:
        return self.session.policy

    @property
    def helper_available(self) -> bool:
        return self.session.helper_available

    @property
    def _last_report(self) -> CleanReport | None:
        return self.session.last_report

    @_last_report.setter
    def _last_report(self, report: CleanReport | None) -> None:
        self.session.last_report = report

    @property
    def _last_plan(self) -> CleanPlan | None:
        return self.session.last_plan

    @_last_plan.setter
    def _last_plan(self, plan: CleanPlan | None) -> None:
        self.session.last_plan = plan

    def _build_header(self) -> Adw.HeaderBar:
        hb = Adw.HeaderBar()
        self.back_btn = icon_button("go-previous-symbolic", _("Back"))
        self.back_btn.connect("clicked", lambda *_a: self.leaflet.navigate(Adw.NavigationDirection.BACK))
        self.back_btn.set_visible(False)
        hb.pack_start(self.back_btn)
        self.scan_btn = Gtk.Button(label=_("Scan"))
        self.scan_btn.add_css_class("suggested-action")
        self.scan_btn.set_tooltip_text(_("Scan for cleanable data (F5)"))
        self.scan_btn.connect("clicked", lambda *_a: self.start_scan())
        hb.pack_start(self.scan_btn)
        self.spinner = Gtk.Spinner()
        self.spinner.set_tooltip_text(_("Scanning…"))
        hb.pack_start(self.spinner)

        menu = Gio.Menu()
        section = Gio.Menu()
        section.append(_("Preferences"), "app.preferences")
        section.append(_("View Log"), "win.view-log")
        menu.append_section(None, section)
        section = Gio.Menu()
        section.append(_("Keyboard Shortcuts"), "app.shortcuts")
        section.append(_("Help"), "app.help")
        if self.updater is not None:
            section.append(_("Check for Updates"), "win.check-updates")
        section.append(_("About Headroom"), "app.about")
        menu.append_section(None, section)
        mb = Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu)
        mb.set_tooltip_text(_("Main menu"))
        mb.update_property([Gtk.AccessibleProperty.LABEL], [_("Main menu")])
        hb.pack_end(mb)
        self.dry_toggle = Gtk.ToggleButton(label=_("Dry run"), active=bool(self.config["dry_run"]))
        self.dry_toggle.set_tooltip_text(_("When on, the whole flow runs but nothing is deleted"))
        self.dry_toggle.connect("toggled", self._on_dry_toggled)
        hb.pack_end(self.dry_toggle)
        self.dry_pill = Gtk.Label(label=_("DRY RUN"), valign=Gtk.Align.CENTER)
        self.dry_pill.add_css_class("dry-run-pill")
        hb.pack_end(self.dry_pill)
        self.dry_pill.set_visible(self.config["dry_run"])
        title = Gtk.Label(label=_("Headroom"))
        title.add_css_class("title")
        hb.set_title_widget(title)
        return hb

    def _build_sidebar(self) -> Gtk.Widget:
        box = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        box.set_size_request(230, -1)
        self.sidebar = Gtk.ListBox()
        self.sidebar.add_css_class("navigation-sidebar")
        self.sidebar_sizes: dict[str, Gtk.Label] = {}
        self.sidebar_rows: dict[str, Gtk.ListBoxRow] = {}
        for key in SIDEBAR:
            if key == "overview":
                icon, label = "view-grid-symbolic", _("Overview")
            elif key in CATEGORY_INFO:
                icon, label = CATEGORY_INFO[key][0], CATEGORY_INFO[key][1]
            else:
                icon, label = FINDER_INFO[key]
            row = Gtk.ListBoxRow()
            row.page = key
            b = Gtk.Box(spacing=10)
            for m in ("top", "bottom"):
                getattr(b, f"set_margin_{m}")(4)
            b.append(Gtk.Image(icon_name=icon))
            lbl = Gtk.Label(label=label, xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
            b.append(lbl)
            size = Gtk.Label(xalign=1)
            size.add_css_class("dim-label")
            size.add_css_class("sidebar-size")
            b.append(size)
            row.set_child(b)
            self.sidebar.append(row)
            self.sidebar_sizes[key] = size
            self.sidebar_rows[key] = row

        def header(row, before):
            if before is not None and row.page in ("Code Editors", "downloads"):
                if row.get_header() is None:
                    sep = Gtk.Separator()
                    sep.set_margin_top(6)
                    sep.set_margin_bottom(6)
                    row.set_header(sep)
            else:
                row.set_header(None)

        self.sidebar.set_header_func(header)
        self.sidebar.connect("row-activated", lambda _lb, row: self.show_page(row.page))
        self.sidebar.select_row(self.sidebar_rows["overview"])
        box.set_child(self.sidebar)
        return box

    def _build_action_bar(self) -> Gtk.ActionBar:
        bar = Gtk.ActionBar()
        self.total_label = Gtk.Label(xalign=0)
        self.total_label.add_css_class("selection-total")
        bar.pack_start(self.total_label)
        self.clean_btn = Gtk.Button(label=_("Clean…"))
        self.clean_btn.add_css_class("destructive-action")
        self.clean_btn.connect("clicked", lambda *_a: self.on_clean())
        bar.pack_end(self.clean_btn)
        self.preview_btn = Gtk.Button(label=_("Preview…"))
        self.preview_btn.connect("clicked", lambda *_a: self.on_preview())
        bar.pack_end(self.preview_btn)
        self.select_none_btn = Gtk.Button(label=_("Select none"))
        self.select_none_btn.add_css_class("flat")
        self.select_none_btn.connect("clicked", lambda *_a: self.set_selected(list(self.selected), False))
        bar.pack_end(self.select_none_btn)
        self.action_bar = bar
        return bar

    def _install_actions(self) -> None:
        for name, cb in (
            ("view-log", lambda *_a: self.view_log(None)),
            ("undo-trash", lambda *_a: self.undo_trash()),
            ("scan", lambda *_a: self.start_scan()),
        ):
            act = Gio.SimpleAction.new(name, None)
            act.connect("activate", cb)
            self.add_action(act)

    # --------------------------------------------------------------------- help
    def show_help(self, topic_id: str | None = None) -> None:
        """Open (or raise) the Help window on *topic_id*, or on the topic for the current page."""
        from ...domain.help import topic_for_page
        from .help_window import HelpWindow

        topic_id = topic_id or topic_for_page(self.content.get_visible_child_name())
        win = self._help_window
        if win is None:
            win = HelpWindow(self, topic_id)
            win.connect("close-request", self._on_help_closed)
            self._help_window = win
        else:
            win.show_topic(topic_id)
        win.present()

    def _on_help_closed(self, *_a) -> bool:
        self._help_window = None
        return False

    # --------------------------------------------------------------- navigation
    def show_page(self, key: str) -> None:
        if self.cleaning:
            return
        self._dismiss_toasts()  # a toast must not cover the new page's action row
        self.content.set_visible_child_name(key)
        row = self.sidebar_rows.get(key)
        if row is not None and self.sidebar.get_selected_row() is not row:
            self.sidebar.select_row(row)
        if self.leaflet.get_folded():
            self.leaflet.set_visible_child(self.content)
        if key in self.finders and key == "downloads" and not self.finders[key].found and not self.finders[key].busy:
            self.finders[key].start()

    def _on_folded(self, *_a) -> None:
        self.back_btn.set_visible(self.leaflet.get_folded() and self.leaflet.get_visible_child() is self.content)

    # ---------------------------------------------------------------- selection
    def visible_result(self, r: ScanResult) -> bool:
        return self.session.visible(r)

    def set_selected(self, keys: list[str], value: bool) -> None:
        for cid in self.session.set_selected(keys, value):
            for page in self.pages.values():
                row = page.app_rows.get(cid)
                if row is not None:
                    row.refresh()
        self.update_totals()

    def select_all_safe(self) -> None:
        keys = self.session.safe_keys()
        self.set_selected(keys, True)
        self.toast(ngettext("{n} Safe item selected", "{n} Safe items selected", len(keys)).format(n=len(keys)))

    def selected_results(self) -> list[ScanResult]:
        return self.session.selected_results()

    def update_totals(self) -> None:
        sel = self.selected_results()
        size = self.session.selected_size()
        verb = _("Would free") if self.config["dry_run"] else _("Selected")
        self.total_label.set_label(
            ngettext("{verb}: {n} item · {size}", "{verb}: {n} items · {size}", len(sel)).format(
                verb=verb, n=len(sel), size=fmt_size(size)
            )
        )
        busy = self.scanning or self.cleaning
        self.clean_btn.set_sensitive(bool(sel) and not busy)
        self.preview_btn.set_sensitive(bool(sel) and not busy)
        self.select_none_btn.set_sensitive(bool(sel) and not self.cleaning)
        self.scan_btn.set_sensitive(not self.cleaning)
        if self.updater is not None:
            self.updater.refresh()
        self.scan_btn.set_label(_("Stop") if self.scanning else _("Scan"))
        self.clean_btn.set_label(_("Simulate…") if self.config["dry_run"] else _("Clean…"))
        for cat, page in self.pages.items():
            total = page.total
            self.sidebar_sizes[cat].set_label(fmt_size(total) if total else "")
        grand = sum(p.total for p in self.pages.values())
        self.sidebar_sizes["overview"].set_label(fmt_size(grand) if self.scanned_once and grand else "")

    def set_sidebar_size(self, key: str, size: int) -> None:
        """Size shown on a finder's sidebar row once its search has results."""
        self.sidebar_sizes[key].set_label(fmt_size(size) if size else "")

    def _on_dry_toggled(self, btn: Gtk.ToggleButton) -> None:
        self.config.set("dry_run", btn.get_active())
        self._save_config()
        self.dry_pill.set_visible(btn.get_active())
        self._dismiss_toasts()  # a toast about the other mode would now be wrong
        self.update_totals()

    # -------------------------------------------------------------------- scan
    def submit(self, fn: Callable[[], None], budgeted: bool = True) -> None:
        def wrapped():
            slots = self.budget.acquire() if budgeted else 0
            try:
                fn()
            except Exception as exc:  # never lose a worker error silently
                import traceback

                traceback.print_exc()
                idle(show_error, self, _("Unexpected error"), str(exc))
            finally:
                self.budget.release(slots)

        self.executor.submit(wrapped)

    def start_scan(self) -> None:
        if self.scanning:
            self.scan_cancel.set()
            return
        settings = self.session.begin_scan()
        if settings is None:
            return
        self.scan_cancel = threading.Event()
        self.spinner.start()
        self.update_totals()
        cancel = self.scan_cancel
        throttle = Throttle()

        def work():
            def progress(label, n, total):
                if throttle.ready(n == total):
                    idle(self._on_scan_progress, label, n, total)

            # this coordinator already holds one budget slot (submitted budgeted); the pool takes
            # up to 3 more, so coordinator + pool never exceed the 4-worker budget
            workers = self.budget.acquire(3)
            try:
                self.session.run_scan(
                    settings,
                    cancel,
                    on_registry=lambda reg: idle(self._on_registry, reg),
                    on_cleaner=lambda c, results, running: idle(self._on_cleaner, c, results, running),
                    progress=progress,
                    max_workers=workers,
                )
            finally:
                self.budget.release(workers)
            idle(self._on_scan_done, cancel.is_set())

        self.submit(work)

    def _on_registry(self, reg: RegistryView) -> None:
        errors = self.session.apply_registry(reg)
        if errors:
            self.toast(_("{n} cleaner definition(s) were skipped — see the terminal").format(n=len(errors)))
            for e in errors:
                print("headroom: registry:", e)

    def _on_scan_progress(self, label: str, n: int, total: int) -> None:
        self.spinner.set_tooltip_text(_("Scanning {label} ({n}/{total})").format(label=label, n=n, total=total))

    def _on_cleaner(self, c, results: list[ScanResult], running: bool) -> None:
        self.session.apply_cleaner(c, results, running)
        page = self.pages.get(c.category)
        if page is not None:
            page.set_cleaner(c, results, running)
        self.update_totals()

    def _on_scan_done(self, cancelled: bool) -> None:
        self.session.finish_scan()
        self.spinner.stop()
        self.spinner.set_tooltip_text(_("Scanning…"))
        for page in self.pages.values():
            page.refresh()
        self.overview.refresh_disks()
        self.overview.update(list(self.results.values()))
        self.update_totals()
        total = sum(p.total for p in self.pages.values())
        self.toast(
            _("Scan stopped") if cancelled else _("Scan complete: {size} reclaimable").format(size=fmt_size(total))
        )

    def refresh_visibility(self) -> None:
        self.session.drop_hidden_selection()
        for page in self.pages.values():
            page.refresh()
        self.overview.update(list(self.results.values()))
        self.update_totals()

    def scan_root_sizes(self) -> None:
        if self.scanning or self.cleaning:
            return

        def work():
            try:
                sizes, values = self.session.measure_root()
            except HelperError as exc:
                idle(self.toast, str(exc))
                return
            idle(self._on_root_sizes, sizes, values)

        self.submit(work)

    def _on_root_sizes(self, sizes: dict[str, int], values: dict[str, Any]) -> None:
        self.session.apply_root_sizes(sizes, values)
        self.toast(_("System items measured"))
        self.start_scan()

    # ----------------------------------------------------------- guard & plan
    def _guard(self, results: list[ScanResult], then: Callable[[set[str]], None]) -> None:
        """Running-app guard: Retry / Skip / Cancel. Never kills processes."""
        running = self.session.running_conflicts(results)
        if not running:
            then(set())
            return

        def on_result(choice: str) -> None:
            if choice == "retry":
                self._guard(results, then)
            elif choice == "skip":
                then({k for k, _label in running})

        running_guard(self, [label for _k, label in running], on_result)

    def _build_plan(self, skip: set[str], *, with_excludes: bool = True) -> CleanPlan:
        return self.session.build_plan(skip, with_excludes=with_excludes)

    def on_preview(self) -> None:
        sel = self.selected_results()

        def go(skip: set[str]) -> None:
            plan = self._build_plan(skip, with_excludes=False)
            if not plan.items:
                self.toast(_("Nothing to preview"))
                return

            def closed(excluded: set[str]) -> None:
                self.session.save_preview_excludes(excluded)
                self._save_config()

            self._preview = PreviewDialog(
                self, plan, set(self.config["preview_excludes"]), closed, on_clean=self._clean_from_preview
            )
            self._preview.present()

        self._guard(sel, go)

    def _clean_from_preview(self) -> None:
        """Clean pressed inside Preview: the running-app guard runs again (an app may have started)."""
        self._guard(self.selected_results(), self._confirm_and_clean)

    def on_clean(self) -> None:
        self._guard(self.selected_results(), self._confirm_and_clean)

    def _confirm_and_clean(self, skip: set[str]) -> None:
        plan = self._build_plan(skip)
        if not plan.items:
            self.toast(_("Nothing to clean"))
            return
        self._dismiss_toasts()  # an old toast (e.g. "Dry run: ...") must not sit over the confirmation
        confirm_clean(self, plan, lambda: self.clean_plan(plan, rescan=True))

    # ------------------------------------------------------------------- clean
    def clean_plan(
        self,
        plan: CleanPlan,
        policy: paths.SafetyPolicy | None = None,
        after: Callable[[CleanReport], None] | None = None,
        rescan: bool = False,
        permanent: bool = False,
    ) -> None:
        """Run an already-confirmed plan on a worker and show progress."""
        if not self.session.begin_clean():
            self.toast(_("Wait for the current scan to finish"))
            return
        self.clean_cancel.clear()
        self._return_page = self.content.get_visible_child_name() or "overview"
        self.sidebar.set_sensitive(False)
        self.progress.start(plan.dry_run, plan.size)
        self.content.set_visible_child_name("progress")
        self.update_totals()
        use_policy = policy or self.policy
        allow = self.session.allow_permanent(permanent)

        def work():
            report = self.session.run_clean(
                plan,
                use_policy,
                allow_permanent=allow,
                cancel=self.clean_cancel,
                progress=lambda done, total, cur: idle(self.progress.progress, done, total, cur),
                on_item=lambda r: idle(self.progress.add_result, r),
            )
            idle(self._on_clean_done, report, plan, after, rescan, use_policy)

        self.submit(work)

    def _on_clean_done(self, report: CleanReport, plan: CleanPlan, after, rescan: bool, policy) -> None:
        rescan_ids = self.session.finish_clean(report, plan)
        self.sidebar.set_sensitive(True)
        self._dismiss_toasts()
        self.result_view.show(report, plan)
        self.content.set_visible_child_name("result")
        self.overview.refresh_disks()
        if after:
            after(report)
        if report.trash_failed and not report.dry_run:
            self._offer_delete_instead(report, policy, after)
        if rescan and rescan_ids:
            self._rescan_cleaners(rescan_ids)
        self.update_totals()

    def _offer_delete_instead(self, report: CleanReport, policy, after) -> None:
        entries = report.trash_failed
        size = sum(e.size for e in entries)

        def go():
            self.clean_plan(self.session.delete_instead_plan(entries), policy, after, permanent=True)

        ask(
            self,
            ngettext(
                "{n} item could not be moved to the Trash", "{n} items could not be moved to the Trash", len(entries)
            ).format(n=len(entries)),
            _("This happens on some removable drives. Delete {size} permanently instead?").format(size=fmt_size(size)),
            _("Delete Permanently"),
            go,
        )

    def _rescan_cleaners(self, cleaner_ids: set[str]) -> None:
        settings = self.session.settings()

        def work():
            for c, results, running in self.session.run_rescan(cleaner_ids, settings):
                idle(self._on_cleaner, c, results, running)
            idle(lambda: self.overview.update(list(self.results.values())))

        self.submit(work)

    def _leave_result(self) -> None:
        self.show_page(self._return_page if self._return_page not in ("progress", "result") else "overview")
        report = self.session.last_report
        if report is None:
            return
        if report.dry_run:
            self.toast(_("Dry run: would free {size}").format(size=fmt_size(report.freed)))
        elif report.trashed:
            trashed_size, deleted_size, _whole = trash_split(report, self.session.last_plan)
            n = len(report.trashed)
            if deleted_size == 0:
                title = ngettext("Moved {n} item to Trash", "Moved {n} items to Trash", n).format(n=n)
            else:
                title = ngettext(
                    "Freed {size}: {n} item moved to Trash, the rest deleted permanently",
                    "Freed {size}: {n} items moved to Trash, the rest deleted permanently",
                    n,
                ).format(size=fmt_size(report.freed), n=n)
            toast = Adw.Toast(title=esc(title))
            toast.set_button_label(_("Undo"))
            toast.set_action_name("win.undo-trash")
            toast.set_timeout(10)
            self._add_toast(toast)
        else:
            self.toast(_("Freed {size} — permanent deletions cannot be undone").format(size=fmt_size(report.freed)))

    def undo_trash(self) -> None:
        outcome = self.session.undo_trash()
        self.toast(ngettext("Restored {n} item", "Restored {n} items", outcome.restored).format(n=outcome.restored))
        if outcome.errors:
            show_error(self, _("Some items could not be restored"), "\n".join(outcome.errors[:10]))
        for fp in self.finders.values():
            if fp.found:
                fp.start()

    # -------------------------------------------------------------------- misc
    def toast(self, text: str) -> None:
        self._add_toast(Adw.Toast(title=esc(text)))

    def _add_toast(self, toast: Adw.Toast) -> None:
        """Show *toast*, or hold it until the visible one is gone.

        libadwaita 1.1 crashes when a toast that was queued behind another is dismissed before it
        was ever shown, so at most one toast is ever handed to the overlay.
        """
        if self._toast_head is None and not self._toast_settling:
            self._show_toast(toast)
        else:
            self._toast_pending.append(toast)

    def _show_toast(self, toast: Adw.Toast) -> None:
        self._toast_head = toast
        self._toast_live = False
        self._toast_dismiss_asked = False
        toast.connect("dismissed", self._on_toast_dismissed)
        self.toasts.add_toast(toast)
        GLib.timeout_add(TOAST_SETTLE_MS, self._toast_shown, toast)

    def _toast_shown(self, toast: Adw.Toast) -> bool:
        if toast is self._toast_head:
            self._toast_live = True
            if self._toast_dismiss_asked:
                toast.dismiss()
        return False

    def _on_toast_dismissed(self, _toast: Adw.Toast) -> None:
        self._toast_head = None
        self._toast_live = False
        # the overlay still holds the old toast until the loop turns (libadwaita 1.1): a toast handed
        # over now would sit queued behind it, and dismissing it there crashes
        self._toast_settling = True
        GLib.idle_add(self._promote_toast)

    def _promote_toast(self) -> bool:
        self._toast_settling = False
        if self._toast_head is None and self._toast_pending:
            self._show_toast(self._toast_pending.pop(0))
        return False

    def live_toasts(self) -> list[Adw.Toast]:
        return ([self._toast_head] if self._toast_head is not None else []) + self._toast_pending

    def _dismiss_toasts(self) -> None:
        self._toast_pending.clear()
        if self._toast_head is None:
            return
        if self._toast_live:
            self._toast_head.dismiss()
        else:
            self._toast_dismiss_asked = True  # dismissing before the overlay has it is a CRITICAL / crash

    def _save_config(self) -> None:
        try:
            self.config.save()
        except OSError as exc:
            print("headroom: could not save config:", exc)

    def has_tool(self, name: str) -> bool:
        return shutil.which(name) is not None

    def launch(self, argv: list[str]) -> None:
        try:
            Gio.Subprocess.new(argv, Gio.SubprocessFlags.NONE)
        except GLib.Error as exc:
            show_error(self, _("Could not start {app}").format(app=argv[0]), exc.message)

    def on_preferences_changed(self) -> None:
        self.session.preferences_changed()
        self.refresh_visibility()
        for fp in self.finders.values():
            fp.refresh_description()

    def view_log(self, path: str | None) -> None:
        path = path or latest_log()
        win = Gtk.Window(transient_for=self, modal=False, title=_("Clean log"), default_width=900, default_height=560)
        scroller = Gtk.ScrolledWindow()
        tv = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR)
        tv.add_css_class("log-view")
        if not path:
            text = _("No clean has been run yet.")
        else:
            lines = [path, ""]
            for rec in read_log(path):
                what = rec.get("path") or " ".join(rec.get("argv") or []) or ""
                err = f"  ! {rec['error']}" if rec.get("error") else ""
                lines.append(
                    f"{rec.get('ts', '')}  {rec.get('result', ''):8} {rec.get('option', ''):32} "
                    f"{fmt_size(rec.get('bytes', 0)):>10}  {what}{err}"
                )
            text = "\n".join(lines)
        tv.get_buffer().set_text(text)
        scroller.set_child(tv)
        win.set_child(scroller)
        win.present()

    def shutdown(self) -> None:
        self.scan_cancel.set()
        self.clean_cancel.set()
        self.executor.shutdown(wait=False, cancel_futures=True)


def privileged_note() -> str:
    return _(
        "System items need the helper: install the .deb (or run `sudo make install-helper`) to enable system cleaning."
    )
