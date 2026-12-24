"""Row-level report_only (ScanResult.report_only) is honoured by the GTK Overview and option rows."""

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


def _rows(*, option_report_only: bool, row_report_only: bool, label: str):
    from headroom.domain.models import CleanerDef, Option, ScanResult

    opt = Option(id="x.opt", label="Opt", description="d", rating="safe", report_only=option_report_only)
    cleaner = CleanerDef(id="x", label="X", category="System", options=[opt])
    return ScanResult(
        key=f"x.opt:{label}",
        option=opt,
        cleaner=cleaner,
        label=label,
        size=10_000,
        size_known=True,
        commands=[["true"]],
        report_only=row_report_only,
    )


def _titles(overview):
    out, child = [], overview.top.get_first_child()
    while child is not None:
        if hasattr(child, "get_title"):
            out.append(child.get_title())
        child = child.get_next_sibling()
    return out


def test_row_report_only_hidden_from_overview_and_checkbox(app):
    from headroom.interfaces.gtk.category_view import OptionRow

    win = app.window
    normal = _rows(option_report_only=False, row_report_only=False, label="normalrow")
    row_ro = _rows(option_report_only=False, row_report_only=True, label="rowonly")
    opt_ro = _rows(option_report_only=True, row_report_only=False, label="optonly")
    win.overview.update([normal, row_ro, opt_ro])
    titles = _titles(win.overview)
    assert "normalrow" in titles
    assert "rowonly" not in titles and "optonly" not in titles
    assert OptionRow(win, normal).check.get_visible()
    assert not OptionRow(win, row_ro).check.get_visible()
    assert not OptionRow(win, opt_ro).check.get_visible()
