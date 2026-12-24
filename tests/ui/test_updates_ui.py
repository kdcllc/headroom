"""Update banner and controller driven in the real window (network, pkexec and apt all patched)."""

import json
import os
import threading

import pytest

gi = pytest.importorskip("gi")
if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
    pytest.skip("no display (run under xvfb-run)", allow_module_level=True)
try:
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
except ValueError:
    pytest.skip("GTK 4 / libadwaita typelibs missing", allow_module_level=True)

from gi.repository import Adw, Gtk  # noqa: E402

from headroom.application import updates as app_updates  # noqa: E402
from headroom.domain import updates  # noqa: E402
from headroom.domain.errors import AuthCancelled  # noqa: E402
from headroom.interfaces.gtk import updates as ui_updates  # noqa: E402
from headroom.interfaces.gtk.preferences import PreferencesWindow  # noqa: E402
from tests.ui.harness import iterate_until, pump  # noqa: E402

REL = updates.ReleaseInfo(
    "99.0.0", "v99.0.0", "https://github.com/kdcllc/headroom/releases/tag/v99.0.0", "Some notes", ""
)


class FakeSource:
    """UpdateSource double: no network, dpkg or pkexec."""

    def __init__(self):
        self.can = True
        self.can_threads = []
        self.install_outcome = None
        self.install_calls = 0

    def fetch_latest(self):
        raise AssertionError("fetch_latest is faked via application.updates.check")

    def can_self_install(self):
        self.can_threads.append(threading.current_thread())
        return self.can

    def install(self):
        self.install_calls += 1
        if isinstance(self.install_outcome, Exception):
            raise self.install_outcome
        return self.install_outcome


@pytest.fixture
def ctl(app, monkeypatch):
    win = app.window
    c = win.updater
    c.source = FakeSource()
    toasts = []
    monkeypatch.setattr(win, "toast", toasts.append)
    monkeypatch.setattr(ui_updates, "ask", lambda parent, heading, body, accept, cb, destructive=True: cb())
    saved = {k: win.config[k] for k in ("auto_update_check", "last_update_check", "skipped_version")}
    c.toasts = toasts
    c.release = None
    c.banner.hide()
    yield c
    for k, v in saved.items():
        win.config.set(k, v)
    win.session.scanning = win.session.cleaning = False
    c.release, c.checking, c.installing = None, False, False
    c.updated_version, c.can_install = None, False
    c.banner.hide()
    c.refresh()
    pump(0.1)


def _check(ctl, monkeypatch, result, manual=True):
    def fake(config, now, source, manual=False, **kw):
        config.set("last_update_check", int(now))
        if isinstance(result, Exception):
            raise result
        return result

    monkeypatch.setattr(app_updates, "check", fake)
    ctl._run_check(manual=manual)
    assert iterate_until(lambda: not ctl.checking, 10)
    pump(0.1)


def _install(ctl, monkeypatch, outcome):
    ctl.source.install_outcome = outcome
    ctl.on_install_clicked()
    assert iterate_until(lambda: not ctl.installing, 10)
    pump(0.1)


def test_banner_starts_hidden_and_menu_action_exists(app):
    c = app.window.updater
    assert not c.banner.get_reveal_child()
    assert app.window.lookup_action("check-updates") is not None


def test_available_release_reveals_banner_with_version(ctl, monkeypatch):
    _check(ctl, monkeypatch, REL)
    assert ctl.banner.get_reveal_child() and "99.0.0" in ctl.banner.label.get_label()
    assert ctl.release == REL and ctl.toasts == []


def test_skip_stores_version_in_config_file_and_hides(ctl, app, monkeypatch):
    _check(ctl, monkeypatch, REL)
    ctl.banner.skip_btn.emit("clicked")
    assert not ctl.banner.get_reveal_child()
    assert app.window.config["skipped_version"] == "99.0.0"
    with open(app.window.config.path, encoding="utf-8") as fh:
        assert json.load(fh)["skipped_version"] == "99.0.0"


def test_dismiss_hides_without_skipping(ctl, app, monkeypatch):
    _check(ctl, monkeypatch, REL)
    ctl.banner.close_btn.emit("clicked")
    assert not ctl.banner.get_reveal_child() and app.window.config["skipped_version"] == ""


@pytest.mark.parametrize("can", [True, False])
def test_install_button_follows_can_self_install(ctl, monkeypatch, can):
    ctl.source.can = can
    _check(ctl, monkeypatch, REL)
    assert ctl.banner.install_btn.get_visible() is can
    assert ctl.banner.view_btn.get_visible()


def test_install_button_insensitive_while_busy(ctl, app, monkeypatch):
    _check(ctl, monkeypatch, REL)
    assert ctl.banner.install_btn.get_sensitive()
    for attr in ("scanning", "cleaning"):
        setattr(app.window.session, attr, True)
        ctl.refresh()
        assert not ctl.banner.install_btn.get_sensitive()
        setattr(app.window.session, attr, False)
        ctl.refresh()
        assert ctl.banner.install_btn.get_sensitive()


def test_install_click_while_busy_does_nothing(ctl, app, monkeypatch):
    _check(ctl, monkeypatch, REL)
    app.window.session.scanning = True
    ctl.source.install = lambda: pytest.fail("must not install")
    ctl.on_install_clicked()
    assert not ctl.installing


def test_successful_install_shows_restart_now(ctl, monkeypatch):
    _check(ctl, monkeypatch, REL)
    _install(ctl, monkeypatch, {"id": "self.update", "ok": True, "version": "99.0.0"})
    assert ctl.banner.restart_btn.get_visible() and not ctl.banner.install_btn.get_visible()
    assert "Updated to 99.0.0" in ctl.banner.label.get_label()


def test_updated_label_uses_helper_version_not_banner_version(ctl, monkeypatch):
    _check(ctl, monkeypatch, REL)
    _install(ctl, monkeypatch, {"id": "self.update", "ok": True, "version": "99.0.1"})
    assert "Updated to 99.0.1" in ctl.banner.label.get_label()


def test_auth_cancelled_shows_cancelled_toast_and_keeps_banner(ctl, monkeypatch):
    _check(ctl, monkeypatch, REL)
    _install(ctl, monkeypatch, AuthCancelled("authentication was cancelled"))
    assert ctl.toasts == ["Update cancelled"]
    assert ctl.banner.get_reveal_child() and ctl.banner.install_btn.get_sensitive()


def test_helper_failure_toasts_error_and_restores_banner(ctl, monkeypatch):
    _check(ctl, monkeypatch, REL)
    _install(ctl, monkeypatch, {"id": "self.update", "ok": False, "error": "checksum mismatch"})
    assert ctl.toasts == ["Update failed: checksum mismatch"]
    assert "99.0.0" in ctl.banner.label.get_label() and not ctl.banner.restart_btn.get_visible()


def test_restart_now_requests_restart_and_quits(ctl, app, monkeypatch):
    quits = []
    monkeypatch.setattr(app, "quit", lambda: quits.append(1))
    app.restart_requested = False
    try:
        ctl.restart()
        assert app.restart_requested is True and quits == [1]
    finally:
        app.restart_requested = False


def test_manual_check_with_nothing_new_toasts_up_to_date(ctl, monkeypatch):
    from headroom import __version__

    _check(ctl, monkeypatch, None)
    assert ctl.toasts == [f"Headroom is up to date ({__version__})"]
    assert not ctl.banner.get_reveal_child()


@pytest.mark.parametrize("exc", [updates.UpdateOffline(), updates.UpdateRateLimited(), updates.UpdateBadResponse()])
def test_manual_check_error_toasts_its_message(ctl, monkeypatch, exc):
    _check(ctl, monkeypatch, exc)
    assert ctl.toasts == [str(exc)] and not ctl.banner.get_reveal_child()


def test_automatic_error_is_silent_but_saves_last_check(ctl, app, monkeypatch):
    app.window.config.set("last_update_check", 0)
    _check(ctl, monkeypatch, updates.UpdateOffline(), manual=False)
    assert ctl.toasts == [] and not ctl.banner.get_reveal_child()
    assert app.window.config["last_update_check"] > 0
    with open(app.window.config.path, encoding="utf-8") as fh:
        assert json.load(fh)["last_update_check"] == app.window.config["last_update_check"]


def test_automatic_nothing_new_is_silent(ctl, monkeypatch):
    _check(ctl, monkeypatch, None, manual=False)
    assert ctl.toasts == [] and not ctl.banner.get_reveal_child()


def _rows(widget):
    out = []
    child = widget.get_first_child()
    while child is not None:
        if isinstance(child, Adw.ActionRow):
            out.append(child)
        out.extend(_rows(child))
        child = child.get_next_sibling()
    return out


def test_preferences_has_auto_update_check_switch(app):
    cfg = app.window.config
    before = cfg["auto_update_check"]
    changed = []
    prefs = PreferencesWindow(app.window, cfg, lambda: changed.append(1))
    try:
        (row,) = [r for r in _rows(prefs) if r.get_title() == "Automatic update checks"]
        sw = row.get_activatable_widget()
        assert isinstance(sw, Gtk.Switch) and sw.get_active() is before
        sw.set_active(not before)
        assert cfg["auto_update_check"] is (not before)
    finally:
        cfg.set("auto_update_check", before)
        prefs.destroy()
        pump(0.1)


def test_manual_check_after_install_keeps_restart_now(ctl, monkeypatch):
    _check(ctl, monkeypatch, REL)
    _install(ctl, monkeypatch, {"id": "self.update", "ok": True, "version": "99.0.0"})
    ctl.toasts.clear()
    _check(ctl, monkeypatch, REL)
    assert "Updated to 99.0.0" in ctl.banner.label.get_label()
    assert ctl.banner.restart_btn.get_visible() and not ctl.banner.install_btn.get_visible()
    assert ctl.toasts == ["Restart Headroom to finish updating"]
    ctl.banner.hide()
    _check(ctl, monkeypatch, REL)
    assert ctl.banner.get_reveal_child()


def test_manual_nothing_new_hides_stale_banner(ctl, monkeypatch):
    from headroom import __version__

    _check(ctl, monkeypatch, REL)
    assert ctl.banner.get_reveal_child()
    ctl.toasts.clear()
    _check(ctl, monkeypatch, None)
    assert not ctl.banner.get_reveal_child() and ctl.release is None
    assert ctl.toasts == [f"Headroom is up to date ({__version__})"]


def test_install_click_while_checking_does_nothing(ctl, monkeypatch):
    _check(ctl, monkeypatch, REL)
    ctl.checking = True
    ctl.source.install = lambda: pytest.fail("must not install")
    ctl.on_install_clicked()
    assert not ctl.installing


def test_check_result_during_install_leaves_installing_label(ctl, app, monkeypatch):
    _check(ctl, monkeypatch, REL)
    ctl.installing = True
    ctl.banner.show_installing()
    ctl.toasts.clear()
    snap = ui_updates._Snapshot(app.window.config)
    ctl._on_checked(snap, REL, True, True)
    assert ctl.banner.label.get_label() == "Installing…"
    assert not ctl.banner.install_btn.get_sensitive() and ctl.toasts == []


def test_can_self_install_runs_off_main_thread(ctl, monkeypatch):
    seen = ctl.source.can_threads
    _check(ctl, monkeypatch, REL)
    assert len(seen) == 1 and seen[0] is not threading.main_thread()


def _widgets(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        yield from _widgets(child)
        child = child.get_next_sibling()


def _menu_labels(model):
    out = []
    for i in range(model.get_n_items()):
        lab = model.get_item_attribute_value(i, "label", None)
        if lab is not None:
            out.append(lab.get_string())
        for link in ("section", "submenu"):
            sub = model.get_item_link(i, link)
            if sub is not None:
                out.extend(_menu_labels(sub))
    return out


def test_window_without_update_source_has_no_banner_check_or_menu_entry(app, monkeypatch):
    from headroom.infrastructure.backend import SystemBackend
    from headroom.interfaces.gtk.window import MainWindow

    timers = []
    monkeypatch.setattr(ui_updates.GLib, "timeout_add_seconds", lambda *a, **k: timers.append(a))
    win = MainWindow(app, app.window.config, SystemBackend(), None)
    try:
        assert win.updater is None and win.lookup_action("check-updates") is None
        assert not any(isinstance(w, ui_updates.UpdateBanner) for w in _widgets(win))
        menus = [w.get_menu_model() for w in _widgets(win) if isinstance(w, Gtk.MenuButton)]
        labels = [lab for m in menus if m is not None for lab in _menu_labels(m)]
        assert "About Headroom" in labels and "Check for Updates" not in labels
        assert timers == []
    finally:
        win.destroy()
        pump(0.1)
