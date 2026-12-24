"""Help window (F1) with searchable topics, and the keyboard-shortcuts window (Ctrl+?)."""

from __future__ import annotations

from xml.sax.saxutils import escape

from gi.repository import Adw, Gtk, Pango

from ...domain import help as helpdata
from ...i18n import _
from . import launch


class HelpWindow(Adw.Window):
    def __init__(self, parent: Gtk.Window | None, topic_id: str | None = None):
        super().__init__(title=_("Headroom Help"), modal=False, default_width=900, default_height=680)
        if parent is not None:
            self.set_transient_for(parent)
        self.rows: dict[str, Gtk.ListBoxRow] = {}

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        hb = Adw.HeaderBar()
        title = Gtk.Label(label=_("Help"))
        title.add_css_class("title")
        hb.set_title_widget(title)
        online = Gtk.Button(label=_("Online Documentation"))
        online.set_tooltip_text(helpdata.SITE_URL)
        online.connect("clicked", lambda *_a: self.open_uri(helpdata.SITE_URL))
        hb.pack_end(online)
        report = Gtk.Button(icon_name="dialog-warning-symbolic")
        report.set_tooltip_text(_("Report a problem"))
        report.update_property([Gtk.AccessibleProperty.LABEL], [_("Report a problem")])
        report.connect("clicked", lambda *_a: self.open_uri(helpdata.ISSUES_URL))
        hb.pack_end(report)
        root.append(hb)

        body = Gtk.Box()
        side = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        side.set_size_request(270, -1)
        self.search = Gtk.SearchEntry(placeholder_text=_("Search help"))
        for m in ("start", "end", "top"):
            getattr(self.search, f"set_margin_{m}")(8)
        self.search.connect("search-changed", self._on_search)
        self.search.connect("activate", self._on_search_activate)
        side.append(self.search)
        self.list = Gtk.ListBox()
        self.list.add_css_class("navigation-sidebar")
        empty = Gtk.Label(label=_("No matching topics"))
        empty.add_css_class("dim-label")
        empty.set_margin_top(12)
        self.list.set_placeholder(empty)
        self.list.set_filter_func(self._filter)
        self.list.connect("row-selected", self._on_row_selected)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        scroll.set_child(self.list)
        side.append(scroll)
        body.append(side)
        body.append(Gtk.Separator(orientation=Gtk.Orientation.VERTICAL))

        self.stack = Gtk.Stack(hexpand=True, vexpand=True, transition_type=Gtk.StackTransitionType.CROSSFADE)
        for t in helpdata.TOPICS:
            self.stack.add_named(self._topic_page(t), t.id)
            row = Gtk.ListBoxRow()
            row.topic = t
            b = Gtk.Box(spacing=10)
            for m in ("top", "bottom"):
                getattr(b, f"set_margin_{m}")(4)
            b.append(Gtk.Image(icon_name=t.icon))
            b.append(Gtk.Label(label=t.translated_title(), xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END))
            row.set_child(b)
            self.list.append(row)
            self.rows[t.id] = row
        body.append(self.stack)
        root.append(body)
        self.set_content(root)

        esc_ctl = Gtk.ShortcutController()
        esc_ctl.add_shortcut(
            Gtk.Shortcut.new(
                Gtk.ShortcutTrigger.parse_string("Escape"), Gtk.CallbackAction.new(lambda *_a: self.close() or True)
            )
        )
        find_ctl = Gtk.ShortcutController()
        find_ctl.add_shortcut(
            Gtk.Shortcut.new(
                Gtk.ShortcutTrigger.parse_string("<Primary>f"),
                Gtk.CallbackAction.new(lambda *_a: self.search.grab_focus() or True),
            )
        )
        self.add_controller(esc_ctl)
        self.add_controller(find_ctl)
        self.show_topic(topic_id or helpdata.TOPICS[0].id)

    # ------------------------------------------------------------------ pages
    @staticmethod
    def _topic_page(t: helpdata.HelpTopic) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        for m in ("start", "end", "top", "bottom"):
            getattr(box, f"set_margin_{m}")(28)
        heading = Gtk.Label(label=t.translated_title(), xalign=0, wrap=True)
        heading.add_css_class("title-1")
        box.append(heading)
        for text in t.translated_paragraphs():
            bullet = text.startswith("• ")
            lbl = Gtk.Label(
                label=text[2:] if bullet else text,
                xalign=0,
                wrap=True,
                selectable=True,
                wrap_mode=Pango.WrapMode.WORD_CHAR,
                max_width_chars=80,
            )
            if bullet:
                row = Gtk.Box(spacing=8)
                row.set_margin_start(12)
                row.append(Gtk.Label(label="•", valign=Gtk.Align.START))
                lbl.set_hexpand(True)
                row.append(lbl)
                box.append(row)
            else:
                box.append(lbl)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_child(box)
        return scroll

    # -------------------------------------------------------------- behaviour
    def show_topic(self, topic_id: str) -> None:
        if topic_id not in self.rows:
            topic_id = helpdata.TOPICS[0].id
        if self.search.get_text():
            self.search.set_text("")  # the topic must be visible in the list
            self.list.invalidate_filter()
        self.list.select_row(self.rows[topic_id])
        self.stack.set_visible_child_name(topic_id)

    @property
    def current_topic(self) -> str:
        return self.stack.get_visible_child_name()

    def visible_topics(self) -> list[str]:
        return [tid for tid, row in self.rows.items() if row.get_child_visible()]

    def _filter(self, row: Gtk.ListBoxRow) -> bool:
        return row.topic.matches(self.search.get_text())

    def _on_search(self, *_a) -> None:
        self.list.invalidate_filter()
        query = self.search.get_text()
        matches = [t.id for t in helpdata.search(query)]
        if matches and self.current_topic not in matches:
            self.list.select_row(self.rows[matches[0]])

    def _on_search_activate(self, *_a) -> None:
        matches = helpdata.search(self.search.get_text())
        if matches:
            self.list.select_row(self.rows[matches[0].id])

    def _on_row_selected(self, _lb, row: Gtk.ListBoxRow | None) -> None:
        if row is not None:
            self.stack.set_visible_child_name(row.topic.id)

    def open_uri(self, uri: str) -> None:
        launch.open_uri(self, uri)


def shortcuts_xml() -> str:
    """GtkBuilder XML for the shortcuts window (GTK 4.6 has no API to add sections in code)."""
    groups = []
    for title, items in helpdata.SHORTCUTS:
        shortcuts = "".join(
            '<child><object class="GtkShortcutsShortcut">'
            f'<property name="accelerator">{escape(accel)}</property>'
            f'<property name="title">{escape(_(desc))}</property>'
            "</object></child>"
            for accel, desc in items
        )
        groups.append(
            '<child><object class="GtkShortcutsGroup">'
            f'<property name="title">{escape(_(title))}</property>{shortcuts}</object></child>'
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><interface>'
        f'<object class="GtkShortcutsWindow" id="shortcuts"><property name="modal">1</property>'
        f'<child><object class="GtkShortcutsSection"><property name="section-name">main</property>'
        f'<property name="max-height">12</property>{"".join(groups)}</object></child>'
        "</object></interface>"
    )


def shortcuts_window(parent: Gtk.Window | None) -> Gtk.ShortcutsWindow:
    builder = Gtk.Builder.new_from_string(shortcuts_xml(), -1)
    win = builder.get_object("shortcuts")
    if parent is not None:
        win.set_transient_for(parent)
    return win
