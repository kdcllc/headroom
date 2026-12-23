"""Preview: the exact list of files/dirs/commands a clean would act on."""

from __future__ import annotations

import os
import time
from collections.abc import Callable

from gi.repository import Gio, GObject, Gtk, Pango

from ...domain import planner
from ...domain.models import CleanPlan
from ...i18n import _
from .util import fmt_size

LIMIT = planner.PREVIEW_LIMIT


class PreviewItem(GObject.Object):
    __gtype_name__ = "HeadroomPreviewItem"

    def __init__(self, row: planner.PreviewRow, included: bool):
        super().__init__()
        self.row = row
        self.included = included


class PreviewGroup(GObject.Object):
    """Collapsible group header: one option, its rows are the children."""
    __gtype_name__ = "HeadroomPreviewGroup"

    def __init__(self, label: str, items: list[PreviewItem], query_filter: Gtk.Filter):
        super().__init__()
        self.label = label
        self.items = items
        self.size = sum(i.row.size for i in items)
        children = Gio.ListStore(item_type=PreviewItem)
        for i in items:
            children.append(i)
        self.children = Gtk.FilterListModel(model=children, filter=query_filter)


def _label_factory(get_text: Callable[[PreviewItem], str], *, mono: bool = False, xalign: float = 0,
                   group_text: Callable[[PreviewGroup], str] | None = None,
                   ellipsize: Pango.EllipsizeMode = Pango.EllipsizeMode.END) -> Gtk.SignalListItemFactory:
    f = Gtk.SignalListItemFactory()

    def setup(_f, li):
        lbl = Gtk.Label(xalign=xalign, ellipsize=ellipsize)
        if mono:
            lbl.add_css_class("mono")
        li.set_child(lbl)

    def bind(_f, li):
        item = li.get_item().get_item()
        lbl = li.get_child()
        if isinstance(item, PreviewGroup):
            lbl.set_label(group_text(item) if group_text else "")
            lbl.set_tooltip_text(None)
            return
        text = get_text(item)
        lbl.set_label(text)
        lbl.set_tooltip_text(text if mono else None)

    f.connect("setup", setup)
    f.connect("bind", bind)
    return f


class PreviewDialog(Gtk.Window):
    def __init__(self, parent: Gtk.Window, plan: CleanPlan, excluded: set[str],
                 on_close: Callable[[set[str]], None], on_clean: Callable[[], None] | None = None):
        super().__init__(transient_for=parent, modal=True, title=_("Preview"),
                         default_width=1000, default_height=640)
        self.plan = plan
        self.excluded = set(excluded)
        self.on_close = on_close
        self.on_clean = on_clean
        self._native = None
        self.query = ""

        header = Gtk.HeaderBar()
        self.set_titlebar(header)
        export = Gtk.Button(label=_("Export list…"))
        export.connect("clicked", self._on_export)
        header.pack_start(export)
        if on_clean:
            clean = Gtk.Button(label=_("Simulate…") if plan.dry_run else _("Clean…"))
            clean.add_css_class("suggested-action" if plan.dry_run else "destructive-action")
            clean.connect("clicked", self._on_clean)
            header.pack_end(clean)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        for m in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{m}")(12)
        self.set_child(box)

        intro = Gtk.Label(xalign=0, wrap=True)
        intro.set_label(_("Nothing has been changed yet. These are exactly the files, folders and commands "
                          "that “Clean” will act on. Untick a row to exclude it (remembered for next time)."))
        box.append(intro)
        self.search = Gtk.SearchEntry(placeholder_text=_("Filter by path or item"))
        self.search.connect("search-changed", self._on_search)
        box.append(self.search)

        rows = planner.preview_rows(plan)
        rows.sort(key=lambda r: (r.group, -r.size))
        self.total_rows = len(rows)
        # rows past the limit stay unlisted (but are still cleaned) unless the user unticked them:
        # an excluded row must stay visible so the exclusion can be undone
        shown = rows[:LIMIT] + [r for r in rows[LIMIT:] if r.path in self.excluded]
        shown.sort(key=lambda r: (r.group, -r.size))
        shown_ids = {id(r) for r in shown}
        hidden = [r for r in rows if id(r) not in shown_ids]
        self.hidden_size = sum(r.size for r in hidden if r.kind not in ("command", "root"))
        self.store = Gio.ListStore(item_type=PreviewItem)
        for r in shown:
            toggleable = r.kind not in ("command", "root")
            self.store.append(PreviewItem(r, not (toggleable and r.path in self.excluded)))

        self.filter = Gtk.CustomFilter.new(self._match, None)
        # rows grouped by option (rows are already sorted by group, then size)
        self.groups = Gio.ListStore(item_type=PreviewGroup)
        by_group: dict[str, list[PreviewItem]] = {}
        for it in self.store:
            by_group.setdefault(it.row.group, []).append(it)
        for label, items in by_group.items():
            self.groups.append(PreviewGroup(label, items, self.filter))
        self.tree = Gtk.TreeListModel.new(
            self.groups, False, True,
            lambda obj: obj.children if isinstance(obj, PreviewGroup) else None)
        self.view = Gtk.ColumnView(model=Gtk.NoSelection(model=self.tree), show_row_separators=True)
        self.view.add_css_class("data-table")
        self._add_columns()
        scroller = Gtk.ScrolledWindow(vexpand=True)
        scroller.set_child(self.view)
        box.append(scroller)

        self.summary = Gtk.Label(xalign=0)
        self.summary.add_css_class("dim-label")
        box.append(self.summary)
        if hidden:
            more = Gtk.Label(xalign=0, label=_("…and {n} more ({size}) not listed").format(
                n=len(hidden), size=fmt_size(sum(r.size for r in hidden))))
            box.append(more)
        self._update_summary()
        self.connect("close-request", self._on_close_request)

    # -- columns -------------------------------------------------------------
    def _add_columns(self) -> None:
        f = Gtk.SignalListItemFactory()

        def setup(_f, li):
            box = Gtk.Box(spacing=6)
            cb = Gtk.CheckButton()
            cb.update_property([Gtk.AccessibleProperty.LABEL], [_("Include")])
            box.append(cb)
            box.append(Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END, hexpand=True))
            expander = Gtk.TreeExpander()
            expander.set_child(box)
            li.set_child(expander)

        def bind(_f, li):
            row = li.get_item()
            expander = li.get_child()
            expander.set_list_row(row)
            cb, lbl = expander.get_child().get_first_child(), expander.get_child().get_last_child()
            item = row.get_item()
            if isinstance(item, PreviewGroup):
                cb.set_visible(False)
                lbl.set_visible(True)
                # the header shows its whole label (wrapped); the size sits in the Size column
                lbl.set_label(item.label)
                lbl.set_ellipsize(Pango.EllipsizeMode.NONE)
                lbl.set_wrap(True)
                lbl.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
                lbl.set_tooltip_text(item.label)
                lbl.add_css_class("heading")
                return
            lbl.set_visible(False)
            cb.set_visible(True)
            cb.set_active(item.included)
            exclusive = item.row.kind in ("command", "root")
            cb.set_sensitive(not exclusive)
            cb.set_tooltip_text(_("Deselect the item in the main list to skip a command") if exclusive else None)
            cb._handler = cb.connect("toggled", self._on_toggle, item)

        def unbind(_f, li):
            cb = li.get_child().get_child().get_first_child()
            if getattr(cb, "_handler", None):
                cb.disconnect(cb._handler)
                cb._handler = None
            lbl = li.get_child().get_child().get_last_child()
            lbl.remove_css_class("heading")
            lbl.set_wrap(False)
            lbl.set_ellipsize(Pango.EllipsizeMode.END)

        f.connect("setup", setup)
        f.connect("bind", bind)
        f.connect("unbind", unbind)
        first = Gtk.ColumnViewColumn(title=_("Item"), factory=f)
        first.set_fixed_width(320)
        first.set_resizable(True)
        self.view.append_column(first)

        def col(title, getter, key, *, expand=False, mono=False, xalign=0.0, width=None, group_text=None):
            c = Gtk.ColumnViewColumn(title=title, factory=_label_factory(
                getter, mono=mono, xalign=xalign, group_text=group_text,
                ellipsize=Pango.EllipsizeMode.MIDDLE if mono else Pango.EllipsizeMode.END))
            c.set_expand(expand)
            c.set_resizable(True)
            if width:
                c.set_fixed_width(width)
            self.view.append_column(c)
            return c

        col(_("Path or command"), lambda i: i.row.path, lambda i: i.row.path, expand=True, mono=True)
        col(_("Size"), lambda i: fmt_size(i.row.size), lambda i: i.row.size, xalign=1,
        group_text=lambda g: fmt_size(g.size))
        col(_("Type"), lambda i: i.row.kind, lambda i: i.row.kind)
        col(_("Modified"), lambda i: time.strftime("%Y-%m-%d", time.localtime(i.row.mtime)) if i.row.mtime else "—",
            lambda i: i.row.mtime)

    # -- behaviour ---------------------------------------------------------------
    def _match(self, item, _data=None) -> bool:
        if not self.query:
            return True
        q = self.query.lower()
        return q in item.row.path.lower() or q in item.row.group.lower()

    def _on_search(self, entry) -> None:
        self.query = entry.get_text().strip()
        self.filter.changed(Gtk.FilterChange.DIFFERENT)

    def _on_toggle(self, cb, item) -> None:
        item.included = cb.get_active()
        if item.included:
            self.excluded.discard(item.row.path)
        else:
            self.excluded.add(item.row.path)
        self._update_summary()

    def _update_summary(self) -> None:
        excl = [it for it in self.store if not it.included]
        size = sum(it.row.size for it in self.store if it.included and it.row.kind not in ("command", "root"))
        size += sum(i.result.size for i in self.plan.items if not i.entries)
        size += self.hidden_size
        self.summary.set_label(_("{n} rows · {size} · {x} excluded").format(
            n=self.total_rows, size=fmt_size(size), x=len(excl)))

    def current_plan_text(self) -> str:
        from ...domain.models import CleanPlan, PlanItem
        items = []
        for it in self.plan.items:
            entries = [e for e in it.entries if e.path not in self.excluded]
            items.append(PlanItem(it.result, entries, it.commands, it.root_actions))
        return planner.export_text(CleanPlan(items, self.plan.dry_run))

    def _on_export(self, *_a) -> None:
        native = Gtk.FileChooserNative(title=_("Export list"), transient_for=self,
                                       action=Gtk.FileChooserAction.SAVE, accept_label=_("Export"))
        native.set_current_name("headroom-preview.tsv")

        def on_response(n, response):
            if response == Gtk.ResponseType.ACCEPT:
                path = n.get_file().get_path()
                try:
                    with open(path, "w", encoding="utf-8") as fh:
                        fh.write(self.current_plan_text())
                except OSError as exc:
                    from .util import show_error
                    show_error(self, _("Could not export the list"), str(exc))
            self._native = None
        native.connect("response", on_response)
        self._native = native  # keep a reference while it is shown
        native.show()

    def _finish(self) -> None:
        cb = self.on_close
        self.on_close = None
        if cb:
            cb(self.excluded)

    def _on_close_request(self, *_a) -> bool:
        self._finish()
        return False

    def _on_clean(self, *_a) -> None:
        self._finish()
        on_clean = self.on_clean
        self.destroy()
        if on_clean:
            on_clean()


def export_path_default() -> str:
    return os.path.join(os.path.expanduser("~"), "headroom-preview.tsv")
