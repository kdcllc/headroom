"""Start host programs (a browser, the file manager, Disk Usage Analyzer) from the GUI.

In the snap, the launcher points GTK at the snap's own libraries and data. Host programs must
not inherit that, so every launch here applies ``packaging.host_env_changes()``.
"""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, Gtk  # noqa: E402

from ...infrastructure import packaging  # noqa: E402


def _apply_to_context(ctx: Gio.AppLaunchContext) -> None:
    for name, value in packaging.host_env_changes().items():
        if value is None:
            ctx.unsetenv(name)
        else:
            ctx.setenv(name, value)


def _apply_to_launcher(launcher: Gio.SubprocessLauncher) -> None:
    for name, value in packaging.host_env_changes().items():
        if value is None:
            launcher.unsetenv(name)
        else:
            launcher.setenv(name, value, True)


def launch_context(widget: Gtk.Widget) -> Gio.AppLaunchContext:
    ctx = widget.get_display().get_app_launch_context()
    _apply_to_context(ctx)
    return ctx


def open_uri(widget: Gtk.Widget, uri: str) -> bool:
    """Open ``uri`` in the default host app; False (and a logged warning) if that fails."""
    try:
        return Gio.AppInfo.launch_default_for_uri(uri, launch_context(widget))
    except GLib.Error as exc:
        print(f"headroom: could not open {uri}: {exc.message}")
        return False


def spawn(argv: list[str]) -> Gio.Subprocess:
    """Start a host program; raises GLib.Error like ``Gio.Subprocess.new``."""
    launcher = Gio.SubprocessLauncher.new(Gio.SubprocessFlags.NONE)
    _apply_to_launcher(launcher)
    return launcher.spawnv(argv)
