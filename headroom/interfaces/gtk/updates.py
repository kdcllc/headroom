"""Update notice: banner widget and the controller for checking and installing releases."""

from __future__ import annotations

import logging
import threading
import time
from typing import TYPE_CHECKING, Any

from gi.repository import Gio, GLib, Gtk

from ... import __version__
from ...application import updates
from ...application.ports import ConfigStore, UpdateSource
from ...domain.errors import AuthCancelled
from ...domain.updates import ReleaseInfo, UpdateBadResponse, UpdateError, due
from ...i18n import _
from . import launch
from .confirm import ask
from .util import idle

if TYPE_CHECKING:
    from .window import MainWindow

log = logging.getLogger(__name__)

CHECK_DELAY_S = 3
NOTES_LIMIT = 1500


class _Snapshot:
    """Dict-backed ConfigStore handed to the worker thread: ``set`` writes the copy, ``save`` is a no-op."""

    def __init__(self, config: ConfigStore) -> None:
        self._data: dict[str, Any] = {k: config[k] for k in config}

    def __getitem__(self, key: str, /) -> Any:
        return self._data[key]

    def __iter__(self):
        return iter(self._data)

    def set(self, key: str, value: Any) -> None:
        self._data[key] = value

    def save(self) -> None:
        return None


class UpdateBanner(Gtk.Revealer):
    """Slide-down notice; starts hidden."""

    def __init__(self) -> None:
        super().__init__(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN, reveal_child=False)
        box = Gtk.Box(spacing=8)
        box.add_css_class("update-banner")
        self.label = Gtk.Label(xalign=0, hexpand=True)
        box.append(self.label)
        self.install_btn = Gtk.Button(label=_("Install…"))
        self.restart_btn = Gtk.Button(label=_("Restart Now"))
        self.view_btn = Gtk.Button(label=_("View Release"))
        self.skip_btn = Gtk.Button(label=_("Skip This Version"))
        self.close_btn = Gtk.Button(icon_name="window-close-symbolic")
        self.close_btn.set_tooltip_text(_("Dismiss"))
        self.close_btn.update_property([Gtk.AccessibleProperty.LABEL], [_("Dismiss")])
        for b in (self.install_btn, self.restart_btn, self.view_btn, self.skip_btn, self.close_btn):
            box.append(b)
        self.restart_btn.set_visible(False)
        self.set_child(box)

    def show_available(self, version: str, can_install: bool) -> None:
        self.label.set_label(_("Headroom {version} is available").format(version=version))
        self.install_btn.set_visible(can_install)
        self.restart_btn.set_visible(False)
        for b in (self.view_btn, self.skip_btn, self.close_btn):
            b.set_visible(True)
        self.set_reveal_child(True)

    def show_installing(self) -> None:
        self.label.set_label(_("Installing…"))
        self.install_btn.set_sensitive(False)
        self.restart_btn.set_visible(False)

    def show_updated(self, version: str) -> None:
        self.label.set_label(_("Updated to {version}").format(version=version))
        self.install_btn.set_visible(False)
        for b in (self.view_btn, self.skip_btn):
            b.set_visible(False)
        self.restart_btn.set_visible(True)
        self.set_reveal_child(True)

    def hide(self) -> None:
        self.set_reveal_child(False)


class UpdateController:
    """Runs checks and installs off the main thread; the window only wires it in."""

    def __init__(self, window: MainWindow, source: UpdateSource) -> None:
        self.window = window
        self.source = source
        self.release: ReleaseInfo | None = None
        self.checking = False
        self.installing = False
        self.can_install = False
        self.updated_version: str | None = None
        self.banner = UpdateBanner()
        self.banner.install_btn.connect("clicked", lambda *_a: self.on_install_clicked())
        self.banner.view_btn.connect("clicked", lambda *_a: self.open_release())
        self.banner.skip_btn.connect("clicked", lambda *_a: self.skip())
        self.banner.close_btn.connect("clicked", lambda *_a: self.banner.hide())
        self.banner.restart_btn.connect("clicked", lambda *_a: self.restart())
        self.action = Gio.SimpleAction.new("check-updates", None)
        self.action.connect("activate", lambda *_a: self.check_now())
        window.add_action(self.action)

    # ------------------------------------------------------------------ state
    def refresh(self) -> None:
        """Re-evaluate sensitivity after a scan/clean/check/install state change."""
        busy = self.window.scanning or self.window.cleaning
        self.action.set_enabled(not (self.checking or self.installing))
        if self.installing:
            return
        self.banner.install_btn.set_sensitive(not busy)
        self.banner.install_btn.set_tooltip_text(_("Wait for the scan or clean to finish") if busy else None)

    # ------------------------------------------------------------ automatic
    def start(self) -> None:
        GLib.timeout_add_seconds(CHECK_DELAY_S, self._auto_check)

    def _auto_check(self) -> bool:
        if due(self.window.config, time.time()):
            self._run_check(manual=False)
        return GLib.SOURCE_REMOVE

    def check_now(self) -> None:
        if not (self.checking or self.installing):
            self._run_check(manual=True)

    def _run_check(self, manual: bool) -> None:
        snapshot = _Snapshot(self.window.config)
        now = time.time()
        self.checking = True
        self.refresh()

        def work() -> None:
            try:
                result: ReleaseInfo | None | Exception = updates.check(snapshot, now, self.source, manual=manual)
            except Exception as exc:  # noqa: BLE001 - surfaced on the main thread
                result = exc
            can_install = False
            if isinstance(result, ReleaseInfo):
                try:
                    can_install = self.source.can_self_install()
                except Exception:  # noqa: BLE001 - treat as notify-only
                    can_install = False
            idle(self._on_checked, snapshot, result, manual, can_install)

        threading.Thread(target=work, name="headroom-update-check", daemon=True).start()

    def _on_checked(self, snapshot: _Snapshot, result, manual: bool, can_install: bool = False) -> None:
        self.checking = False
        self.window.config.set("last_update_check", snapshot["last_update_check"])
        self.window._save_config()
        if self.installing:
            self.refresh()
            return
        if isinstance(result, UpdateError):
            log.warning("update check failed: %s", result.english)
            if manual:
                self.window.toast(str(result))
        elif isinstance(result, Exception):
            log.warning("update check failed: %s", result)
            if manual:
                self.window.toast(str(UpdateBadResponse()))
        elif self.updated_version is not None:
            if manual:
                self.banner.show_updated(self.updated_version)
                self.window.toast(_("Restart Headroom to finish updating"))
        elif result is not None:
            self.release = result
            self.can_install = can_install
            self.banner.show_available(result.version, can_install)
        elif manual:
            self.release = None
            self.banner.hide()
            self.window.toast(_("Headroom is up to date ({version})").format(version=__version__))
        self.refresh()

    # --------------------------------------------------------------- actions
    def open_release(self) -> None:
        if self.release is not None:
            launch.open_uri(self.window, self.release.html_url)

    def skip(self) -> None:
        if self.release is not None:
            self.window.config.set("skipped_version", self.release.version)
            self.window._save_config()
        self.banner.hide()

    def on_install_clicked(self) -> None:
        rel = self.release
        if (
            rel is None
            or self.installing
            or self.checking
            or self.updated_version is not None
            or self.window.scanning
            or self.window.cleaning
        ):
            return
        notes = (rel.notes or "").strip()[:NOTES_LIMIT]
        body = "\n\n".join(
            p for p in (notes, _("The password prompt that follows authorises Headroom's system helper.")) if p
        )
        ask(
            self.window,
            _("Install Headroom {version}?").format(version=rel.version),
            body,
            _("Install"),
            self._install,
            destructive=False,
        )

    def _install(self) -> None:
        self.installing = True
        self.banner.show_installing()
        self.refresh()

        def work() -> None:
            try:
                result: dict | Exception = self.source.install()
            except Exception as exc:  # noqa: BLE001 - surfaced on the main thread
                result = exc
            idle(self._on_installed, result)

        threading.Thread(target=work, name="headroom-self-update", daemon=True).start()

    def _on_installed(self, result) -> None:
        self.installing = False
        rel = self.release
        if isinstance(result, dict) and result.get("ok"):
            self.updated_version = str(result.get("version") or (rel.version if rel else ""))
            self.banner.show_updated(self.updated_version)
        else:
            if isinstance(result, AuthCancelled):
                self.window.toast(_("Update cancelled"))
            else:
                detail = str(result) if isinstance(result, Exception) else str(result.get("error", ""))
                self.window.toast(_("Update failed: {detail}").format(detail=detail))
            if rel is not None:
                self.banner.show_available(rel.version, self.can_install)
        self.refresh()

    def restart(self) -> None:
        app = self.window.get_application()
        app.restart_requested = True
        app.quit()
