#!/usr/bin/env python3
"""Generate the site screenshots from a fictional demo machine (run under ``xvfb-run -a``).

    xvfb-run -a -s "-screen 0 1280x900x24" env GDK_BACKEND=x11 python3 scripts/screenshots.py --out DIR

Nothing of the machine that runs this reaches a PNG:

* Process 1 (this file, no GTK) re-executes itself with an *allowlisted* environment (``HOME`` =
  a fresh demo directory, ``USER``/``LOGNAME`` = ``alex``, ``LANG=C.UTF-8``, the display and D-Bus
  variables, and nothing else), so no ``XDG_*``, tool-cache or other variable reaches ``headroom``
  or ``gi``. It also passes the real HOME, user name, host name and temp prefix to the child as
  ``--forbid`` tokens, for the leak guard only.
* The child seeds a fictional home (``seed_home`` plus extra caches and downloads), patches every
  source of real data at its use site (disks, processes, tools, Docker, the root helper, removable
  media, the ``/tmp`` system root) and drives the real app in dry-run mode: nothing is deleted.
* System roots outside HOME are excluded from the shots: ``paths.SYSTEM_USER_ROOTS`` is emptied
  after each registry load (definitions still validate; ``/tmp/cursor-sandbox-cache`` is never scanned) and the root-only cleaners never run because
  the helper is reported as not installed. The disk bars use fictional sizes for ``/`` and the home.
* Views that show the demo home path (the Home disk row, tooltips, the Preview list) are rewritten
  in the widget text to ``/home/alex`` before each shot; the Preview paths and the info popovers use
  ``~`` or that prefix.
* The leak guard walks the whole widget tree before every PNG (labels, titles, subtitles, entries,
  tooltips, list rows) and fails on a forbidden token, any absolute path outside ``/home/alex`` and
  the fixed allowlist ``FICTIONAL_SYSTEM_PATHS``, and any ``/media/`` or ``/run/media/`` path.
* Each PNG is cropped to one window (``import -window <xid>``), then re-encoded without text, time
  or EXIF chunks.

``--inject-leak TEXT`` is a test hook: it sets a visible label to TEXT before the first shot so the
guard can be shown to fail.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_USER = "alex"
FAKE_HOME = "/home/alex"
SIZE = (1280, 800)
# Absolute paths the UI may show besides /home/alex: "/" and the fixed system locations that the
# bundled cleaner descriptions name (static text from data/cleaners, the same on every machine).
FICTIONAL_SYSTEM_PATHS = {
    "/", "/tmp", "/var/tmp", "/var/log/**/*.gz", "/var/crash/*.crash", "/var/cache/apt/archives",
    "/var/cache/fontconfig", "/var/cache/man", "/var/lib/apport/coredump", "/var/lib/apt/lists",
    "/var/lib/docker", "/var/lib/snapd/cache", "/var/lib/systemd/coredump",
    "/etc/systemd/journald.conf.d/50-headroom.conf", "/timeshift/snapshots",
}
ENV_PASS = ("DISPLAY", "GDK_BACKEND", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR",
            "GTK_A11Y", "NO_AT_BRIDGE")
STRIP_CHUNKS = {b"tEXt", b"zTXt", b"iTXt", b"eXIf", b"tIME"}


class Leak(Exception):
    pass


# ---------------------------------------------------------------- process 1: clean environment
def _forbidden_tokens() -> list[str]:
    import pwd
    real_home = os.path.realpath(os.path.expanduser("~"))
    user = pwd.getpwuid(os.getuid()).pw_name
    host = os.uname().nodename
    toks = [os.environ.get("HOME", ""), real_home, "/tmp/", "/home/" + user, "pytest-of-" + user,
            tempfile.gettempdir() + "/", host, ROOT]
    if user != FAKE_USER and len(user) >= 3:
        toks.append(user)
    return [t for t in dict.fromkeys(toks) if t and len(t) >= 3 and t not in ("/", "/home")]


def parent(args) -> int:
    demo = tempfile.mkdtemp(prefix="hr-demo-")
    home = os.path.join(demo, "home")
    os.makedirs(home)
    env = {"HOME": home, "USER": FAKE_USER, "LOGNAME": FAKE_USER, "LANG": "C.UTF-8",
           "PATH": "/usr/bin:/bin", "PYTHONDONTWRITEBYTECODE": "1"}
    env.update({k: os.environ[k] for k in ENV_PASS if k in os.environ})
    cmd = [sys.executable, "-B", os.path.abspath(__file__), "--child", "--out", os.path.abspath(args.out),
           "--demo", demo]
    for tok in _forbidden_tokens() + [demo]:
        cmd += ["--forbid", tok]
    if args.inject_leak:
        cmd += ["--inject-leak", args.inject_leak]
    try:
        return subprocess.run(cmd, env=env, cwd=ROOT, check=False).returncode
    finally:
        shutil.rmtree(demo, ignore_errors=True)


# ---------------------------------------------------------------- process 2: the demo machine
def _fallocate(path: str, size: int) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    try:
        os.posix_fallocate(fd, 0, size)
    finally:
        os.close(fd)


SEED_MTIME = 1796126400   # 2026-12-01 12:00 UTC: every seeded file and folder, so the shots are stable


def fictional_size(option_id: str) -> int:
    """Fixed fake size (10-400 MB) of a system option: the same on every machine."""
    return (10 + zlib.crc32(option_id.encode()) % 391) * 1_000_000


def is_system_option(option, home: str) -> bool:
    """True for options that read the host outside HOME: helper, probe or absolute-path sizing."""
    if option.root or option.root_action or option.probe:
        return True
    under = home.rstrip("/") + "/"
    return any(not (p == home or p.startswith(under))
               for p in [t.path for t in option.targets] + list(option.probe_paths))


def seed_demo(home: str) -> None:
    from tests.ui.harness import seed_home
    seed_home(home)
    mb = 1_000_000
    for rel, size in (
            (".config/Cursor/Cache/Cache_Data/data_1", 412 * mb),
            (".config/Cursor/CachedData/aaa/f", 188 * mb),
            (".config/Code/GPUCache/data_0", 96 * mb),
            (".config/Code/Cache/Cache_Data/data_2", 251 * mb),
            (".config/Code/logs/20240101/main.log", 3 * mb),
            (".config/Slack/Cache/Cache_Data/f_0", 140 * mb),
            (".config/google-chrome/Default/Cache/Cache_Data/f_1", 330 * mb),
            (".cache/pip/http/abc", 520 * mb),
            (".cache/yarn/v6/npm-aaa", 610 * mb),
            (".cache/go-build/aa/obj", 275 * mb),
            (".cache/thumbnails/normal/a.png", 64 * mb),
            (".cache/mozilla/firefox/abc.default-release/cache2/entries/x", 190 * mb),
            (".cache/someapp/blob", 38 * mb),
            (".npm/_cacache/content-v2/sha512/aa/bb", 480 * mb),
            (".local/share/Trash/files/old-backup.tar", 700 * mb),
            ("Downloads/ubuntu-22.04.5-desktop-amd64.iso", 330 * mb),
            ("Downloads/sample-dataset.zip", 120 * mb),
            ("Downloads/tool-x86_64.AppImage", 90 * mb)):
        _fallocate(os.path.join(home, rel), size)
    for dp, dns, fns in os.walk(home, topdown=False):
        for name in fns + dns:
            os.utime(os.path.join(dp, name), (SEED_MTIME, SEED_MTIME), follow_symlinks=False)
        os.utime(dp, (SEED_MTIME, SEED_MTIME))


class DemoGuard:
    """The leak guard: every text of every widget, before a PNG is written."""

    PATH_RE = re.compile(r"(?<![\w.\-+@~/<])(/[A-Za-z0-9_.\-+@~]+(?:/[^\s<>\"')\],;]*)?|/(?![\w.]))")

    def __init__(self, forbid: list[str], demo_home: str):
        self.forbid = forbid
        self.demo_home = demo_home

    def rewrite(self, text: str) -> str:
        return text.replace(self.demo_home, FAKE_HOME) if text else text

    def check(self, text: str, where: str) -> None:
        for tok in self.forbid:
            if tok in text:
                raise Leak(f"forbidden token {tok!r} in {where}: {text[:80]!r}")
        for m in self.PATH_RE.finditer(text):
            p = m.group(1).rstrip(".")
            if p == FAKE_HOME or p.startswith(FAKE_HOME + "/") or p in FICTIONAL_SYSTEM_PATHS:
                continue
            raise Leak(f"absolute path {p!r} is not fictional in {where}: {text[:80]!r}")
        if "/media/" in text or "/run/media/" in text:
            raise Leak(f"removable-media path in {where}: {text[:80]!r}")


def iter_widgets(root):
    stack = [root]
    while stack:
        w = stack.pop()
        yield w
        child = w.get_first_child()
        while child is not None:
            stack.append(child)
            child = child.get_next_sibling()


def sanitize_and_guard(guard: DemoGuard, toplevels) -> int:
    """Rewrite the demo-home prefix in all texts, then check every text; returns texts checked."""
    from gi.repository import Gtk
    n = 0
    for top in toplevels:
        for w in iter_widgets(top):
            name = type(w).__name__
            if isinstance(w, Gtk.Label):
                new = guard.rewrite(w.get_label())
                if new != w.get_label():
                    w.set_label(new)
                texts = [w.get_label(), w.get_text()]
            elif isinstance(w, Gtk.Editable):
                texts = [w.get_text()]
            elif isinstance(w, Gtk.Window):
                texts = [w.get_title() or ""]
            else:
                texts = []
            for tip in (w.get_tooltip_text(), w.get_tooltip_markup()):
                if tip:
                    new = guard.rewrite(tip)
                    if new != tip:
                        w.set_tooltip_markup(new) if tip == w.get_tooltip_markup() else w.set_tooltip_text(new)
                    texts.append(new)
            for t in texts:
                if t:
                    guard.check(t, name)
                    n += 1
    return n


def strip_png(path: str) -> None:
    """Drop text, time and EXIF chunks (ImageMagick writes date:* text chunks)."""
    with open(path, "rb") as fh:
        data = fh.read()
    sig, pos, out = data[:8], 8, [data[:8]]
    assert sig == b"\x89PNG\r\n\x1a\n", "not a PNG"
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        kind = data[pos + 4:pos + 8]
        if kind not in STRIP_CHUNKS:
            out.append(data[pos:pos + 12 + length])
        pos += 12 + length
    with open(path, "wb") as fh:
        fh.write(b"".join(out))


def _crc_ok(path: str) -> bool:
    with open(path, "rb") as fh:
        data = fh.read()
    pos = 8
    while pos < len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        body = data[pos + 4:pos + 8 + length]
        if zlib.crc32(body) != struct.unpack(">I", data[pos + 8 + length:pos + 12 + length])[0]:
            return False
        pos += 12 + length
    return True


def child(args) -> int:
    sys.path.insert(0, ROOT)
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    gi.require_version("GdkX11", "4.0")
    from gi.repository import GdkX11, Gtk

    from headroom.core import commands, paths, privileged, procs, registry, scanner
    from headroom.core.config import Config
    from headroom.core.models import ScanResult
    from headroom.i18n import _
    from headroom.ui import largefiles_view, window
    from tests.ui.harness import iterate_until, make_app, pump

    import_bin = shutil.which("import")
    if not import_bin or not os.environ.get("DISPLAY"):
        print("screenshots: needs ImageMagick `import` and a display (run under xvfb-run)", file=sys.stderr)
        return 2
    home = os.environ["HOME"]
    if os.environ.get("USER") != FAKE_USER:
        print("screenshots: environment was not scrubbed", file=sys.stderr)
        return 2

    # ---- fictional machine: patch every use site
    gb = 1_000_000_000
    fake_disks = {"/": (46 * gb, 120 * gb), os.path.realpath(home): (212 * gb, 500 * gb)}
    paths.disk_usage = lambda p: fake_disks.get(p, (46 * gb, 120 * gb))
    system_roots = list(paths.SYSTEM_USER_ROOTS)
    real_load = registry.load_registry

    def load_without_system_roots(*a, **k):
        # definitions validate against the full allow-list; the scan itself never sees /tmp/...
        paths.SYSTEM_USER_ROOTS[:] = system_roots
        try:
            reg = real_load(*a, **k)
        finally:
            paths.SYSTEM_USER_ROOTS[:] = []
        reg.policy.invalidate()
        return reg
    registry.load_registry = load_without_system_roots

    real_home_dir = os.path.realpath(home)
    real_scan_option = scanner.scan_option

    def scan_option_fictional(option, cleaner, ctx):
        """Options sized from host paths, probes or the helper get a fixed fictional size."""
        if not is_system_option(option, real_home_dir):
            return real_scan_option(option, cleaner, ctx)
        if not (option.root_action or option.probe_paths) or option.probe:
            return []
        row = ScanResult(key=option.id, option=option, cleaner=cleaner, label=option.label)
        row.size, row.size_known = fictional_size(option.id), True
        if option.root_action:
            row.root_actions = [dict(option.root_action)]
            row.unavailable = _(scanner.HELPER_MISSING)
        return [row]
    scanner.scan_option = scan_option_fictional
    paths.SafetyPolicy._removable_trash_roots = lambda self: []     # no /media/<user>, /run/media
    procs.iter_procs = lambda *a, **k: iter(())
    commands.which = lambda tool: None
    commands.probe = lambda *a, **k: commands.Probe(None)
    commands.docker_accessible = lambda: False
    commands.tool_cache_dir = lambda kind: None
    privileged.helper_installed = lambda path=None: False
    privileged.scan_all = lambda: ({}, {})
    privileged.scan_sizes = lambda: {}
    privileged.run_plan = lambda actions: []
    window.shutil.which = lambda name: None
    largefiles_view.shutil.which = lambda name: None

    seed_demo(home)
    guard = DemoGuard(args.forbid, os.path.realpath(home))
    guard.demo_home_real = os.path.realpath(home)
    out = args.out
    os.makedirs(out, exist_ok=True)

    app = make_app(Config.load())
    win = app.window
    if win is None or not win.config["dry_run"]:
        print("screenshots: the app must run in dry-run mode", file=sys.stderr)
        return 2
    Gtk.Settings.get_default().set_property("gtk-cursor-blink", False)   # a blinking caret differs per run
    win.toast = lambda *a, **k: None          # no toast may cover a shot
    win.set_default_size(*SIZE)
    win.set_size_request(*SIZE)
    pump(0.6)
    failures: list[str] = []

    def xid_of(w) -> int:
        return GdkX11.X11Surface.get_xid(w.get_surface())

    def shot(name: str, top) -> None:
        try:
            pump(0.5)
            tops = [t for t in Gtk.Window.list_toplevels() if t.get_visible()]
            checked = sanitize_and_guard(guard, tops)
            pump(0.3)
            path = os.path.join(out, name)
            subprocess.run([import_bin, "-window", hex(xid_of(top)), path], check=True, timeout=30)
            strip_png(path)
            assert _crc_ok(path)
            print(f"ok {name}: {os.path.getsize(path)} bytes, {checked} texts checked")
        except Leak as exc:
            failures.append(f"{name}: LEAK {exc}")
        except Exception as exc:  # noqa: BLE001 - any failed shot fails the run
            failures.append(f"{name}: {exc}")

    win.start_scan()
    if not iterate_until(lambda: not win.scanning, 90):
        print("screenshots: scan did not finish", file=sys.stderr)
        return 2
    pump(0.5)
    for r in win.results.values():            # the guard against host sizes: every system row is fictional
        if is_system_option(r.option, real_home_dir) and (r.size != fictional_size(r.option.id) or r.entries):
            failures.append(f"system option {r.option.id} has a host-derived size ({r.size})")
    win.select_all_safe()
    pump(0.4)
    if args.inject_leak:
        win.overview.top_title.set_label(args.inject_leak)
        win.overview.top_title.set_visible(True)

    win.show_page("overview")
    shot("overview.png", win)
    win.show_page("Code Editors")
    shot("category.png", win)
    win.show_page("overview")
    win.on_preview()
    pump(0.8)
    prev = getattr(win, "_preview", None)
    if prev is not None and prev.get_visible():
        prev.set_default_size(1000, 640)
        shot("preview.png", prev)
        prev.close()
        pump(0.3)
    else:
        failures.append("preview.png: the Preview dialog did not open")
    app.on_preferences()
    pump(0.6)
    prefs = [t for t in Gtk.Window.list_toplevels() if t.get_visible() and t is not win]
    if prefs:
        prefs[-1].set_default_size(900, 640)
        shot("preferences.png", prefs[-1])
        prefs[-1].close()
        pump(0.3)
    else:
        failures.append("preferences.png: Preferences did not open")

    win.shutdown()
    win.destroy()
    for f in failures:
        print("screenshots: FAILED " + f, file=sys.stderr)
    return 1 if failures else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--out", default=os.path.join(ROOT, "site", "screenshots"))
    ap.add_argument("--inject-leak", metavar="TEXT", help="test hook: show TEXT in the UI; the guard must fail")
    ap.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--demo", help=argparse.SUPPRESS)
    ap.add_argument("--forbid", action="append", default=[], help=argparse.SUPPRESS)
    args = ap.parse_args()
    return child(args) if args.child else parent(args)


if __name__ == "__main__":
    sys.exit(main())
