"""The row's info (ⓘ) popover must open at a readable width (regression: GTK 4.6 shrank it to
a few pixels and wrapped the text one character per line)."""

import os

import pytest

if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
    pytest.skip("needs a display (run under xvfb-run)", allow_module_level=True)

from .harness import iterate_until, pump  # noqa: E402


def _first_option_row(win):
    for page in win.pages.values():
        for app_row in page.app_rows.values():
            for row in app_row.rows.values():
                return page, app_row, row
    return None


def test_info_popover_opens_wide_and_unselected(app):
    win = app.window
    win.start_scan()
    assert iterate_until(lambda: not win.scanning, 60)
    pump(0.3)
    found = _first_option_row(win)
    assert found is not None, "scan produced no option rows"
    page, app_row, row = found
    win.show_page(page.category)
    app_row.set_expanded(True)
    pump(0.5)

    row.info.popup()
    try:
        pop = row.info.get_popover()
        assert iterate_until(lambda: pop.get_visible() and row.info_label.get_width() > 0, 5)
        pump(0.5)
        assert row.info_label.get_width() >= 250, row.info_label.get_width()
        assert pop.get_width() >= 300, pop.get_width()
        has_selection, _start, _end = row.info_label.get_selection_bounds()
        assert not has_selection
    finally:
        row.info.popdown()
        pump(0.2)
