"""GUI tests for the Help window and the keyboard-shortcuts window."""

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

from headroom.domain import help as helpdata  # noqa: E402
from tests.ui.harness import pump  # noqa: E402


@pytest.fixture
def help_win(app):
    yield app.window
    if app.window._help_window is not None:
        app.window._help_window.close()
        pump(0.2)


def test_f1_opens_the_topic_for_the_current_page(help_win):
    win = help_win
    win.show_page("overview")
    win.get_application().activate_action("help", None)
    pump(0.3)
    hw = win._help_window
    assert hw is not None and hw.get_visible()
    assert hw.current_topic == "getting-started"
    win.show_page("junk")
    win.show_help()  # reuses the open window and switches topic
    pump(0.2)
    assert win._help_window is hw and hw.current_topic == "finders"


def test_every_topic_renders(help_win):
    help_win.show_help()
    hw = help_win._help_window
    for tid in helpdata.TOPIC_IDS:
        hw.show_topic(tid)
        pump(0.05)
        assert hw.current_topic == tid
    hw.show_topic("unknown")
    assert hw.current_topic == helpdata.TOPICS[0].id


def test_search_filters_topics_and_follows_the_first_match(help_win):
    help_win.show_help("getting-started")
    hw = help_win._help_window
    hw.search.set_text("gnupg")
    pump(0.6)  # search-changed is debounced
    assert hw.visible_topics() == ["safety"]
    assert hw.current_topic == "safety"
    hw.search.set_text("zzz-no-such-text")
    pump(0.6)
    assert hw.visible_topics() == []
    hw.show_topic("logs")  # opening a topic clears the search
    pump(0.6)
    assert hw.search.get_text() == "" and len(hw.visible_topics()) == len(helpdata.TOPICS)
    assert hw.current_topic == "logs"


def test_closing_help_releases_the_window(help_win):
    help_win.show_help()
    help_win._help_window.close()
    pump(0.2)
    assert help_win._help_window is None


def test_shortcuts_window_and_accelerators(app):
    from headroom.interfaces.gtk.help_window import shortcuts_window

    sw = shortcuts_window(app.window)
    assert isinstance(sw, Gtk.ShortcutsWindow)
    sw.present()
    pump(0.2)
    sw.close()
    assert app.get_accels_for_action("app.help") == ["F1"]
    assert app.get_accels_for_action("app.shortcuts")[0] in ("<Primary>question", "<Control>question")


def test_main_menu_lists_help_entries(app):
    labels = []

    def walk(model):
        for i in range(model.get_n_items()):
            label = model.get_item_attribute_value(i, "label", None)
            if label is not None:
                labels.append(label.get_string())
            section = model.get_item_link(i, "section")
            if section is not None:
                walk(section)

    btn = next(w for w in _descendants(app.window) if isinstance(w, Gtk.MenuButton))
    walk(btn.get_menu_model())
    assert "Check for Updates" in labels
    assert labels.index("Check for Updates") == labels.index("About Headroom") - 1
    labels.remove("Check for Updates")
    assert labels == ["Preferences", "View Log", "Keyboard Shortcuts", "Help", "About Headroom"]


def _descendants(w):
    child = w.get_first_child()
    while child is not None:
        yield child
        yield from _descendants(child)
        child = child.get_next_sibling()


def test_about_names_the_company_and_the_project_site(app):
    app.on_about()
    pump()
    about = next(w for w in Gtk.Window.list_toplevels() if isinstance(w, Gtk.AboutDialog))
    try:
        assert about.get_website() == "https://kdcllc.github.io/headroom/"
        assert about.get_copyright() == "© 2026 King David Consulting LLC"
        assert about.get_authors() == ["King David Consulting LLC <info@kingdavidconsulting.com>"]
    finally:
        about.close()
        pump()
