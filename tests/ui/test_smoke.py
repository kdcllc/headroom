"""GUI smoke tests: run with  xvfb-run -a python3 -m pytest tests/ui  (GDK_BACKEND=x11)."""

import os

import pytest

gi = pytest.importorskip("gi")
if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
    pytest.skip("no display (run under xvfb-run)", allow_module_level=True)
try:
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
except ValueError:
    pytest.skip("GTK 4 / libadwaita typelibs missing", allow_module_level=True)

from gi.repository import Gtk  # noqa: E402

from tests.ui.harness import iterate_until, pump  # noqa: E402


def _dialogs():
    return [w for w in Gtk.Window.list_toplevels() if isinstance(w, Gtk.MessageDialog) and w.get_visible()]


def test_version_check():
    from headroom.interfaces.app import MIN_ADW, MIN_GTK, toolkit_versions
    gtk_v, adw_v = toolkit_versions()
    assert gtk_v >= MIN_GTK and adw_v >= MIN_ADW


def test_launch_and_scan(app):
    win = app.window
    assert win.get_mapped()
    assert win.config["dry_run"] is True  # first run defaults to dry run
    win.start_scan()
    assert iterate_until(lambda: not win.scanning, 60)
    pump(0.3)
    keys = set(win.results)
    assert {"cursor.cache", "vscode.cache", "thumbnails.cache", "trash.home"} <= keys
    assert "cursor.global_storage_info" in keys  # report-only row
    assert not win.results["cursor.global_storage_info"].selectable
    page = win.pages["Code Editors"]
    assert "cursor" in page.app_rows and page.app_rows["cursor"].get_visible()
    assert win.total_label.get_label().startswith("Would free")
    # Safe items pre-selected; Caution never; Advanced hidden
    for key in win.selected:
        assert win.results[key].rating == "safe"
    assert "trash.home" not in win.selected
    assert "vscode.backups" not in win.results or not page.app_rows["vscode"].rows["vscode.backups"].get_visible()


def test_preview_and_cancel_confirmation(app):
    win = app.window
    win._guard = lambda results, then: then(set())
    file_keys = [k for k, r in win.results.items() if r.entries and r.rating == "safe"]
    win.set_selected(list(win.selected), False)
    win.set_selected(file_keys, True)
    win.on_preview()
    pump(0.5)
    preview = win._preview
    assert preview.get_visible()
    assert preview.store.get_n_items() > 0
    paths = {item.row.path for item in preview.store}
    assert any(p.endswith("Cache_Data") for p in paths)
    preview.close()
    pump(0.2)

    before = sorted(os.path.join(dp, f) for dp, _d, fs in os.walk(app.home) for f in fs)
    win.on_clean()
    pump(0.4)
    dlgs = _dialogs()
    assert len(dlgs) == 1
    assert dlgs[0].get_widget_for_response(Gtk.ResponseType.CANCEL) is not None
    dlgs[0].response(Gtk.ResponseType.CANCEL)
    pump(0.3)
    assert not win.cleaning
    after = sorted(os.path.join(dp, f) for dp, _d, fs in os.walk(app.home) for f in fs)
    assert [p for p in after if "headroom" not in p] == [p for p in before if "headroom" not in p]


def test_callbacks_ran_on_main_thread(app):
    from headroom.interfaces.gtk import util
    assert util.callback_threads, "no worker callbacks recorded"
    assert all(util.callback_threads)


def test_finder_downloads(app):
    win = app.window
    win.show_page("downloads")
    fp = win.finders["downloads"]
    assert iterate_until(lambda: not fp.busy and fp.found, 15)
    names = {os.path.basename(f.path) for f in fp.found}
    assert {"ubuntu-22.04.iso", "tool.AppImage"} <= names


def _child_rows(*names, running_now=False):
    """Safe rows as the scanner builds them for ~/.cache/<name>: each with its own running spec."""
    from headroom.domain.models import CleanerDef, Option, ScanResult
    from headroom.infrastructure import procs
    opt = Option(id="other-caches.child", label="Other", description="", rating="safe",
                 split=True, row_running=True)
    cleaner = CleanerDef(id="other-caches", label="Other caches", category="test-only", options=[opt])
    return cleaner, [ScanResult(key=f"{opt.id}:{n}", option=opt, cleaner=cleaner, label=n,
                                commands=[["true"]], running=procs.spec_for_child(n),
                                running_now=running_now) for n in names]


def test_guard_uses_row_running_spec(app, monkeypatch):
    from headroom.infrastructure import backend, procs
    from headroom.interfaces.gtk import window
    _cleaner, rows = _child_rows("busyapp", "idleapp")
    proc = procs.ProcInfo(1234, "busyapp", "/usr/bin/busyapp", ["busyapp"], "", os.getuid())
    monkeypatch.setattr(backend.procs, "iter_procs", lambda *a, **k: iter([proc]))
    listed, skipped = [], []

    def fake_guard(parent, apps, on_result):
        listed.append(apps)
        on_result("skip")
    monkeypatch.setattr(window, "running_guard", fake_guard)
    # through the class: another test replaces _guard on the shared instance
    window.MainWindow._guard(app.window, rows, skipped.append)
    assert listed == [["busyapp"]]
    assert skipped == [{"other-caches.child:busyapp"}]


def test_running_row_not_preselected(app, monkeypatch):
    win = app.window
    cleaner, (busy,) = _child_rows("busyapp", running_now=True)
    _cleaner, (idle_row,) = _child_rows("idleapp")
    with monkeypatch.context() as mp:
        for name in ("results", "by_cleaner", "running", "seen_keys", "selected"):
            mp.setattr(win.session, name, type(getattr(win.session, name))())
        win._on_cleaner(cleaner, [busy, idle_row], False)
        assert win.selected == {idle_row.key}
        win.selected.clear()
        win.select_all_safe()
        assert win.selected == {idle_row.key}
    win.update_totals()


# ------------------------------------------------------------------ task 13: UI conformance
def _busy_proc():
    from headroom.infrastructure import procs
    return procs.ProcInfo(1234, "busyapp", "/usr/bin/busyapp", ["busyapp"], "", os.getuid())


def _inject_rows(win, monkeypatch, rows, cleaner):
    for name in ("results", "by_cleaner", "running", "seen_keys", "selected"):
        monkeypatch.setattr(win.session, name, type(getattr(win.session, name))())
    win._on_cleaner(cleaner, rows, False)
    win.selected = {r.key for r in rows}


def test_preview_clean_reruns_running_guard(app, monkeypatch):
    from headroom.infrastructure import backend, procs
    from headroom.interfaces.gtk import window
    win = app.window
    win.__dict__.pop("_guard", None)  # an earlier test replaces the guard on the shared instance
    cleaner, rows = _child_rows("busyapp")
    _inject_rows(win, monkeypatch, rows, cleaner)
    monkeypatch.setattr(backend.procs, "iter_procs", lambda *a, **k: iter([]))
    win.on_preview()
    pump(0.3)
    preview = win._preview
    assert preview.get_visible()
    # an app started while Preview is open
    monkeypatch.setattr(backend.procs, "iter_procs", lambda *a, **k: iter([_busy_proc()]))
    asked = []
    monkeypatch.setattr(window, "running_guard", lambda parent, apps, cb: (asked.append(apps), cb("cancel")))
    preview._on_clean()
    pump(0.3)
    assert asked == [["busyapp"]]
    assert not _dialogs()  # cancelled: no confirmation, nothing cleaned
    assert not win.cleaning
    assert procs.is_running  # keep the import used


def test_preview_is_grouped_and_collapsible(app, monkeypatch):
    win = app.window
    win.__dict__.pop("_guard", None)
    monkeypatch.setattr(win, "_guard", lambda results, then: then(set()))
    win.refresh_visibility()
    file_keys = [k for k, r in win.results.items() if r.entries and r.rating == "safe"]
    win.set_selected(list(win.selected), False)
    win.set_selected(file_keys, True)
    win.on_preview()
    pump(0.3)
    preview = win._preview
    n_groups, n_rows = preview.groups.get_n_items(), preview.store.get_n_items()
    assert n_groups >= 2 and n_rows >= n_groups
    assert preview.tree.get_n_items() == n_groups + n_rows  # groups start expanded
    first = preview.tree.get_row(0)
    assert first.is_expandable() and first.get_item().label
    first.set_expanded(False)
    assert preview.tree.get_n_items() == n_groups + n_rows - len(first.get_item().items)
    # search narrows the rows inside the groups
    preview.search.set_text("Cache_Data")
    pump(0.3)
    assert preview.tree.get_n_items() < n_groups + n_rows
    preview.close()
    pump(0.2)


def test_dry_run_default_seeds_session(app, tmp_path):
    from headroom.infrastructure.backend import SystemBackend
    from headroom.infrastructure.config import Config
    from headroom.interfaces.gtk.window import MainWindow
    cfg = Config({"dry_run_default": True, "dry_run": False}, path=str(tmp_path / "c.json"))
    assert cfg["dry_run"] is False
    win = MainWindow(app, cfg, SystemBackend())
    try:
        assert cfg["dry_run"] is True and win.dry_toggle.get_active()
        win.dry_toggle.set_active(False)  # the header toggle changes only the session key
        assert cfg["dry_run"] is False and cfg["dry_run_default"] is True
    finally:
        win.shutdown()
        win.destroy()


def _descendants(w):
    child = w.get_first_child()
    while child is not None:
        yield child
        yield from _descendants(child)
        child = child.get_next_sibling()


def test_preferences_switch_binds_dry_run_default(app):
    from gi.repository import Adw

    from headroom.interfaces.gtk.preferences import PreferencesWindow
    win = app.window
    prefs = PreferencesWindow(win, win.config, lambda: None)
    try:
        row = next(w for w in _descendants(prefs) if isinstance(w, Adw.ActionRow)
                   and w.get_title() == "Start in dry-run mode")
        sw = next(w for w in _descendants(row) if isinstance(w, Gtk.Switch))
        session, stored = win.config["dry_run"], win.config["dry_run_default"]
        sw.set_active(not stored)
        assert win.config["dry_run_default"] is (not stored)
        assert win.config["dry_run"] is session  # the session key is untouched
        sw.set_active(stored)
    finally:
        prefs.destroy()


def test_location_shows_root_value_detail():
    from headroom.domain.models import CleanerDef, Option, ScanResult
    from headroom.interfaces.gtk.category_view import describe_location
    for oid, detail in (("snap.retain", "Currently keeping 2 revisions"),
                        ("timeshift.info", "3 snapshots on /dev/sda1")):
        opt = Option(id=oid, label="x", description="", rating="safe", report_only=True)
        c = CleanerDef(id="c", label="C", category="System", options=[opt])
        r = ScanResult(key=oid, option=opt, cleaner=c, label="x", detail=detail)
        assert describe_location(r) == detail


def test_info_text_notes_running_row():
    from headroom.interfaces.gtk.category_view import info_text
    cleaner, (busy,) = _child_rows("busyapp", running_now=True)
    text = info_text(busy)
    assert "must be closed" in text and "running now" in text
    _c, (idle_row,) = _child_rows("idleapp")
    assert "must be closed" in info_text(idle_row) and "running now" not in info_text(idle_row)


def test_large_files_page_texts_and_roots(app, tmp_path, monkeypatch):
    from headroom.infrastructure import largefiles
    from headroom.infrastructure.largefiles import Found
    from headroom.interfaces.gtk import largefiles_view
    desc = largefiles_view.MODES["large"][1]
    assert "AppImage" in desc and "above the size threshold (Preferences)." not in desc
    f = Found("/x/tool.AppImage", "/x", 1, 1, 0.0, "file", category="AppImage")
    monkeypatch.setattr(largefiles, "category_label", lambda c: f"translated:{c}")
    assert largefiles_view.type_text(f) == "translated:AppImage"
    win = app.window
    fp = win.finders["large"]
    sub = tmp_path / "bigroot"
    sub.mkdir()
    win.config.set("large_file_roots", [str(sub)])
    fp.start()
    assert iterate_until(lambda: not fp.busy, 15)
    assert fp.roots == [str(sub)]
    win.config.set("large_file_roots", [])
    fp.start()
    assert iterate_until(lambda: not fp.busy, 15)
    assert fp.roots == [os.path.realpath(app.home)]
    win.config.set("large_file_roots", ["~"])


def test_sidebar_sizes_for_overview_and_finders(app):
    win = app.window
    fp = win.finders["downloads"]
    win.show_page("downloads")
    fp.start()
    assert iterate_until(lambda: not fp.busy and fp.found, 15)
    assert win.sidebar_sizes["downloads"].get_label()
    win.start_scan()
    assert iterate_until(lambda: not win.scanning, 60)
    assert win.sidebar_sizes["overview"].get_label()


def test_overview_go_button_has_accessible_label(app, monkeypatch):
    labels = []
    orig = Gtk.Button.update_property

    def spy(self, props, values):
        labels.extend(values)
        return orig(self, props, values)
    monkeypatch.setattr(Gtk.Button, "update_property", spy)
    win = app.window
    win.overview.update(list(win.results.values()))
    assert any(str(v).startswith("Show in ") for v in labels)


def test_worker_budget_caps_scan_and_jobs(app, monkeypatch):
    import threading

    from headroom.infrastructure import backend
    from headroom.interfaces.gtk import window
    b = window.WorkerBudget(4)
    assert b.acquire(3) == 3 and b.acquire(3) == 1
    b.release(4)
    win = app.window
    seen = {}

    def fake_scan(reg, ctx, **kw):
        seen["workers"] = kw["max_workers"]
        free = 0
        while win.budget._sem.acquire(blocking=False):
            free += 1
        win.budget.release(free)
        seen["free"] = free
    monkeypatch.setattr(backend.scanner, "scan", fake_scan)
    win.start_scan()
    assert iterate_until(lambda: not win.scanning, 30)
    # the coordinator holds one slot: coordinator + pool + free == 4, no nested pool beyond it
    assert seen["workers"] <= 3 and 1 + seen["workers"] + seen["free"] == 4
    lock, live, peak = threading.Lock(), [0], [0]

    def job():
        with lock:
            live[0] += 1
            peak[0] = max(peak[0], live[0])
        pump_wait = threading.Event()
        pump_wait.wait(0.05)
        with lock:
            live[0] -= 1
    done = threading.Event()
    for _i in range(10):
        win.submit(job)
    win.submit(done.set)
    assert iterate_until(done.is_set, 10)
    assert peak[0] <= 4


def _record_deleters(monkeypatch):
    from headroom.domain.models import CleanReport
    from headroom.infrastructure import backend
    made = []

    class FakeDeleter:
        def __init__(self, policy, **kw):
            made.append(kw)

        def run(self, plan, on_item=None):
            return CleanReport(dry_run=True)
    monkeypatch.setattr(backend, "Deleter", FakeDeleter)
    return made


def _run_clean(win, plan, **kw):
    win.clean_plan(plan, **kw)
    assert iterate_until(lambda: not win.cleaning, 15)


def test_category_clean_does_not_allow_permanent(app, monkeypatch):
    from headroom.domain.models import CleanPlan
    win = app.window
    made = _record_deleters(monkeypatch)
    monkeypatch.setitem(win.config, "user_file_method", "trash")
    _run_clean(win, CleanPlan([], dry_run=True))
    assert made[-1]["allow_permanent"] is False
    monkeypatch.setitem(win.config, "user_file_method", "delete")
    _run_clean(win, CleanPlan([], dry_run=True))
    assert made[-1]["allow_permanent"] is True


def test_trash_fallback_delete_answer_allows_permanent(app, monkeypatch, tmp_path):
    from headroom.domain.models import CleanReport, Entry
    from headroom.interfaces.gtk import window
    win = app.window
    made = _record_deleters(monkeypatch)
    monkeypatch.setitem(win.config, "user_file_method", "trash")
    monkeypatch.setattr(window, "ask", lambda parent, heading, body, accept, cb, **k: cb())
    e = Entry(path=str(tmp_path / "x.iso"), root=str(tmp_path), kind="file", size=5)
    win._offer_delete_instead(CleanReport(dry_run=False, trash_failed=[e]), win.policy, None)
    assert iterate_until(lambda: made and not win.cleaning, 15)
    assert made[-1]["allow_permanent"] is True
    assert e.action == "delete"


def test_finder_buttons_trash_or_permanent(app, monkeypatch, tmp_path):
    from headroom.infrastructure.largefiles import Found
    from headroom.interfaces.gtk import largefiles_view
    win = app.window
    fp = win.finders["downloads"]
    f = tmp_path / "big.iso"
    f.write_bytes(b"x" * 10)
    found = Found(str(f), str(tmp_path), 10, 10, 0.0, "file", category="ISO image")
    item = largefiles_view.FoundItem(found)
    item.checked = True
    saved = fp.found
    fp.found = [found]
    fp.store.append(item)
    calls = []
    monkeypatch.setattr(win, "clean_plan", lambda plan, **kw: calls.append((plan, kw)))
    monkeypatch.setattr(largefiles_view, "confirm_clean", lambda parent, plan, run: run())
    monkeypatch.setitem(win.config, "user_file_method", "trash")
    try:
        fp.trash_btn.emit("clicked")
        fp.delete_btn.emit("clicked")
    finally:
        fp.store.remove(fp.store.get_n_items() - 1)
        fp.found = saved
    (trash_plan, trash_kw), (del_plan, del_kw) = calls
    assert trash_kw["permanent"] is False
    assert [e.action for e in trash_plan.items[0].entries] == ["trash"]
    assert del_kw["permanent"] is True
    assert [e.action for e in del_plan.items[0].entries] == ["delete"]
    assert f.exists()


# ------------------------------------------------------------ task 17a: QA fixes in the UI
def _synthetic_plan(root, n_files, group="Flow › Rows", commands=()):
    """A plan of *n_files* distinct-sized file entries (largest first) plus optional command rows."""
    from headroom.domain.models import CleanerDef, CleanPlan, Entry, Option, PlanItem, ScanResult
    opt = Option(id="q17.rows", label="Rows", description="", rating="safe")
    cleaner = CleanerDef(id="q17", label="Flow", category="test-only", options=[opt])
    res = ScanResult(key="q17.rows", option=opt, cleaner=cleaner, label="Rows", size=1000)
    entries = [Entry(path=f"{root}/f{i:02d}", root=root, kind="file", size=1000 - i) for i in range(n_files)]
    return CleanPlan([PlanItem(res, entries, [list(c) for c in commands], [])], dry_run=True), \
        [e.path for e in entries]


def _labels(widget):
    return [w for w in _descendants(widget) if isinstance(w, Gtk.Label)]


def _closing(win, plan, excluded):
    from headroom.interfaces.gtk.preview_dialog import PreviewDialog
    closed = []
    dlg = PreviewDialog(win, plan, set(excluded), closed.append)
    dlg.present()
    pump(0.3)
    return dlg, closed


def test_preview_excluded_row_stays_listed_and_can_be_reticked(app, tmp_path):
    win = app.window
    plan, paths = _synthetic_plan(str(tmp_path), 3, commands=[["true"]])
    dlg, closed = _closing(win, plan, {paths[1], "true"})  # a command path in the exclusions is ignored
    try:
        items = {it.row.path: it for it in dlg.store}
        locked = [c for c in _descendants(dlg.view) if isinstance(c, Gtk.CheckButton)
                  and c.get_visible() and not c.get_sensitive()]
        assert locked, "the command row's checkbox is untoggleable"
        assert paths[1] in items and not items[paths[1]].included  # listed, unticked
        assert items[paths[0]].included and items[paths[2]].included
        assert "1 excluded" in dlg.summary.get_label()
        cmd = items["true"]
        assert cmd.included and cmd.row.kind == "command"  # commands are never excludable
        size_with = dlg.summary.get_label()
        cb = Gtk.CheckButton(active=True)  # ticking the row again
        dlg._on_toggle(cb, items[paths[1]])
        assert items[paths[1]].included and dlg.excluded == {"true"}
        assert "0 excluded" in dlg.summary.get_label() and dlg.summary.get_label() != size_with
    finally:
        dlg.close()
        pump(0.2)
    assert closed == [{"true"}]  # re-ticked: removed from the saved exclusions on close


def test_preview_excluded_rows_past_limit_stay_listed(app, tmp_path, monkeypatch):
    from headroom.interfaces.gtk import preview_dialog
    monkeypatch.setattr(preview_dialog, "LIMIT", 2)
    win = app.window
    plan, paths = _synthetic_plan(str(tmp_path), 6)
    dlg, _closed = _closing(win, plan, {paths[5]})  # the smallest: well past the limit
    try:
        listed = {it.row.path: it for it in dlg.store}
        assert set(listed) == {paths[0], paths[1], paths[5]} and not listed[paths[5]].included
        more = [lbl.get_label() for lbl in _labels(dlg) if "not listed" in lbl.get_label()]
        assert len(more) == 1 and "3 more" in more[0]  # only the unlisted, ticked rows
        assert "1 excluded" in dlg.summary.get_label()
        from headroom.interfaces.gtk.util import fmt_size
        ticked_total = sum(e.size for e in plan.items[0].entries if e.path != paths[5])
        assert fmt_size(ticked_total) in dlg.summary.get_label()  # includes the unlisted rows
    finally:
        dlg.close()
        pump(0.2)


def test_preview_is_built_without_saved_exclusions_and_clean_keeps_them(app, monkeypatch):
    win = app.window
    win.__dict__.pop("_guard", None)
    cleaner, rows = _child_rows("alpha")
    _inject_rows(win, monkeypatch, rows, cleaner)
    excl = "/home/user/q17-excluded"
    monkeypatch.setattr(win, "_guard", lambda results, then: then(set()))
    monkeypatch.setattr(win, "_save_config", lambda: None)
    monkeypatch.setitem(win.config, "preview_excludes", [excl])
    seen = {}
    real = win._build_plan

    def spy(skip, *, with_excludes=True):
        seen["with_excludes"] = with_excludes
        return real(skip, with_excludes=with_excludes)
    monkeypatch.setattr(win, "_build_plan", spy)
    win.on_preview()
    pump(0.3)
    assert seen == {"with_excludes": False}
    preview = win._preview
    preview.excluded.add("/new/path")
    monkeypatch.setattr(win, "_confirm_and_clean",
                        lambda skip: seen.update(saved=sorted(win.config["preview_excludes"])))
    preview._on_clean()  # exclusions are saved before Clean runs from inside the Preview
    pump(0.2)
    assert seen["saved"] == sorted(["/new/path", excl])


def test_downloads_subtitle_follows_user_file_method(app, monkeypatch):
    win = app.window
    fp = win.finders["downloads"]
    monkeypatch.setitem(win.config, "user_file_method", "trash")
    win.on_preferences_changed()
    assert "Trash" in fp.desc.get_label() and "permanently" not in fp.desc.get_label()
    monkeypatch.setitem(win.config, "user_file_method", "delete")
    win.on_preferences_changed()  # live: no restart
    text = fp.desc.get_label()
    assert "permanently" in text and "Move user files to Trash" in text
    monkeypatch.setitem(win.config, "user_file_method", "trash")
    win.on_preferences_changed()
    assert "permanently" not in fp.desc.get_label()


def test_preview_group_header_shows_full_label_and_size(app, tmp_path):
    from headroom.interfaces.gtk.util import fmt_size
    win = app.window
    long_group = "A very long cleaner label › " + "a very long option label " * 6
    plan, _paths = _synthetic_plan(str(tmp_path), 3)
    plan.items[0].result.cleaner.label = long_group
    dlg, _closed = _closing(win, plan, set())
    try:
        group = dlg.groups.get_item(0)
        labels = [lbl for lbl in _labels(dlg.view) if lbl.get_label() == group.label]
        assert labels, "the header shows the full group label, without the size suffix"
        for lbl in labels:
            assert not lbl.get_layout().is_ellipsized() and lbl.get_wrap()
        sizes = [lbl.get_label() for lbl in _labels(dlg.view)]
        assert fmt_size(group.size) in sizes  # the group's size sits in the Size column
    finally:
        dlg.close()
        pump(0.2)


def test_show_page_dismisses_toast_but_new_toast_shows(app):
    win = app.window
    win.show_page("overview")
    pump(0.2)
    win.toast("covers the action row")
    pump(0.2)
    assert len(win.live_toasts()) == 1
    win.show_page("downloads")
    pump(0.5)
    assert win.live_toasts() == []
    win.toast("raised on the page")
    pump(0.2)
    assert [t.get_title() for t in win.live_toasts()] == ["raised on the page"]
    win.show_page("overview")
    pump(0.5)


def test_project_junk_empty_state_points_to_preferences_paths(app):
    win = app.window
    fp = win.finders["junk"]
    fp.found = []
    fp._update_status()
    text = fp.status.get_label()
    assert "Preferences > Paths" in text and "Press Find to search." in text


def test_preview_reticked_row_is_cleaned_and_forgotten(app, monkeypatch, tmp_path):
    from headroom.domain.models import CleanerDef, Entry, Option, ScanResult
    win = app.window
    win.__dict__.pop("_guard", None)
    p = str(tmp_path / "q17-row")
    opt = Option(id="q17.re", label="Re", description="", rating="safe")
    cleaner = CleanerDef(id="q17re", label="Flow", category="test-only", options=[opt])
    res = ScanResult(key="q17.re", option=opt, cleaner=cleaner, label="Re", size=10,
                     entries=[Entry(path=p, root=str(tmp_path), kind="file", size=10)])
    _inject_rows(win, monkeypatch, [res], cleaner)
    monkeypatch.setattr(win, "_guard", lambda results, then: then(set()))
    monkeypatch.setattr(win, "_save_config", lambda: None)
    monkeypatch.setitem(win.config, "preview_excludes", [p])
    assert p not in [e.path for it in win._build_plan(set()).items for e in it.entries]  # excluded now
    win.on_preview()
    pump(0.3)
    preview = win._preview
    item = next(it for it in preview.store if it.row.path == p)
    assert not item.included
    preview._on_toggle(Gtk.CheckButton(active=True), item)
    seen = {}
    monkeypatch.setattr(win, "_confirm_and_clean", lambda skip: seen.update(
        saved=list(win.config["preview_excludes"]),
        entries=[e.path for it in win._build_plan(skip).items for e in it.entries]))
    preview._on_clean()
    pump(0.2)
    assert p not in seen["saved"] and p in seen["entries"]


def test_dismissing_a_promoted_toast_via_show_page_does_not_crash(app):
    win = app.window
    win.show_page("overview")
    pump(0.6)
    win.toast("A")
    win.toast("B")
    win._toast_head.dismiss()
    win.show_page("downloads")
    pump(0.6)
    assert win.live_toasts() == []
    win.show_page("overview")


# ------------------------------------------------------------ task 17c: QA polish, toast settling
def test_project_junk_hint_wraps_instead_of_ellipsizing(app):
    win = app.window
    win.show_page("junk")
    pump(0.4)
    fp = win.finders["junk"]
    fp.found = []
    fp._update_status()
    pump(0.3)
    text = fp.status.get_label()
    layout = fp.status.get_layout()
    assert fp.status.get_wrap() and not layout.is_ellipsized()
    assert layout.get_text() == text and "Preferences > Paths." in text
    win.show_page("overview")
    pump(0.3)


def test_preferences_paths_show_home_as_tilde_and_keep_stored_value(app, monkeypatch):
    from headroom.interfaces.gtk.preferences import PreferencesWindow, display_path
    win = app.window
    home = os.path.expanduser("~")
    assert display_path(home) == "~" and display_path(home + "/proj/a") == "~/proj/a"
    assert display_path("/opt/other") == "/opt/other" and display_path(home + "x/b") == home + "x/b"
    stored = ["~/a", home + "/proj/b", "/opt/c"]
    monkeypatch.setitem(win.config, "project_roots", stored)
    prefs = PreferencesWindow(win, win.config, lambda: None)
    try:
        shown = [r.get_title() for r in prefs.roots_group._rows]
        assert shown == ["~/a", "~/proj/b", "/opt/c"]
        assert win.config["project_roots"] == stored
    finally:
        prefs.destroy()
        pump(0.2)


def test_toast_added_while_previous_is_settling_waits_its_turn(app):
    win = app.window
    win.show_page("overview")
    pump(0.5)
    win.toast("A")
    pump(0.3)
    win._toast_head.dismiss()
    assert iterate_until(lambda: win._toast_head is None, 5)
    win.toast("B")                                  # the overlay still holds A: B must not be handed over
    assert win._toast_head is None and [t.get_title() for t in win._toast_pending] == ["B"]
    win.show_page("downloads")                      # clears B without ever dismissing a never-shown toast
    pump(0.5)
    assert win.live_toasts() == []
    for gap in (0, 0.05, 0.1, 0.15, 0.2, 0.3, 0.5):  # a toast dismissed right after it was handed over
        win.toast("X")
        win.show_page("downloads")
        pump(gap)
        win.toast("Y")
        win.toast("Z")
        win.show_page("overview")
        pump(0.3)
    pump(1)
    assert win.live_toasts() == []
