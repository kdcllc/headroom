"""GUI flow tests (spec §6): guard, trash-failed prompt, scan/clean exclusion, single instance.

Every test passes alone and in any order. Run under xvfb-run with GDK_BACKEND=x11.
"""

import json
import os
import subprocess
import sys

import pytest

gi = pytest.importorskip("gi")
if not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
    pytest.skip("no display (run under xvfb-run)", allow_module_level=True)
try:
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
except ValueError:
    pytest.skip("GTK 4 / libadwaita typelibs missing", allow_module_level=True)

from gi.repository import Gio, Gtk  # noqa: E402

from tests.ui.harness import iterate_until, pump  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _dialogs():
    return [w for w in Gtk.Window.list_toplevels()
            if isinstance(w, Gtk.MessageDialog) and w.get_visible()]


def _dialog_with(label):
    for d in _dialogs():
        if any(isinstance(b, Gtk.Button) and b.get_label() == label for b in _buttons(d)):
            return d
    return None


def _buttons(w):
    out, child = [], w.get_first_child()
    while child is not None:
        out.append(child)
        out.extend(_buttons(child))
        child = child.get_next_sibling()
    return out


def _fresh_state(win, monkeypatch):
    win.__dict__.pop("_guard", None)
    for name in ("results", "by_cleaner", "running", "seen_keys", "selected"):
        monkeypatch.setattr(win, name, type(getattr(win, name))())


def _busy_row():
    from headroom.core import procs
    from headroom.core.models import CleanerDef, Option, ScanResult
    opt = Option(id="flow.child", label="Flow", description="", rating="safe", split=True,
                 row_running=True)
    cleaner = CleanerDef(id="flow", label="Flow", category="test-only", options=[opt])
    row = ScanResult(key="flow.child:busyapp", option=opt, cleaner=cleaner, label="busyapp",
                     commands=[["true"]], running=procs.spec_for_child("busyapp"))
    proc = procs.ProcInfo(1234, "busyapp", "/usr/bin/busyapp", ["busyapp"], "", os.getuid())
    return row, proc


# ------------------------------------------------------------ G-08: Retry / Skip / Cancel guard
@pytest.mark.parametrize("response,expected", [("Skip these items", "skip"), ("Cancel", "cancel")])
def test_guard_dialog_skip_and_cancel_never_kill(app, monkeypatch, response, expected):
    from headroom.ui import window
    from headroom.ui.window import MainWindow
    row, proc = _busy_row()
    monkeypatch.setattr(window.procs, "iter_procs", lambda *a, **k: iter([proc]))
    kills = []
    monkeypatch.setattr(os, "kill", lambda *a: kills.append(a))
    monkeypatch.setattr(os, "killpg", lambda *a: kills.append(a))
    got = []
    MainWindow._guard(app.window, [row], got.append)
    pump(0.2)
    dlg = _dialog_with("Retry")
    assert dlg is not None and "busyapp" in dlg.get_property("text")
    assert got == []                                   # nothing proceeds before an answer
    next(b for b in _buttons(dlg) if isinstance(b, Gtk.Button) and b.get_label() == response).emit("clicked")
    pump(0.2)
    assert got == ([{row.key}] if expected == "skip" else [])
    assert not _dialogs() and kills == []


def test_guard_dialog_retry_rechecks_and_proceeds_once_app_closed(app, monkeypatch):
    from headroom.ui import window
    from headroom.ui.window import MainWindow
    row, proc = _busy_row()
    running = [proc]
    monkeypatch.setattr(window.procs, "iter_procs", lambda *a, **k: iter(list(running)))
    got = []
    MainWindow._guard(app.window, [row], got.append)
    pump(0.2)
    running.clear()                                    # the user closes the app, then clicks Retry
    next(b for b in _buttons(_dialog_with("Retry")) if isinstance(b, Gtk.Button)
         and b.get_label() == "Retry").emit("clicked")
    pump(0.3)
    assert got == [set()] and not _dialogs()


# ------------------------------------------------ G-08: trash failed -> ask -> permanent delete
def _trash_plan(home, name):
    from headroom.core.models import CleanerDef, CleanPlan, Entry, Option, PlanItem, ScanResult
    root = os.path.join(home, ".cache", "flowtrash")
    path = os.path.join(root, name)
    os.makedirs(root, exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(b"z" * 32)
    opt = Option(id="flow.trash", label="T", description="", rating="safe")
    c = CleanerDef(id="flow", label="Flow", category="test-only", options=[opt])
    res = ScanResult(key="flow.trash", option=opt, cleaner=c, label="T", size=32)
    e = Entry(path=path, root=root, kind="file", size=32, action="trash")
    return CleanPlan([PlanItem(res, [e], [], [])], dry_run=False), path


def _fail_trash(monkeypatch):
    from headroom.core import trash
    calls = []

    def boom(path, use_gio=True):
        calls.append(path)
        raise trash.TrashError("{msg}", msg="no trash on this drive")
    monkeypatch.setattr(trash, "trash", boom)
    return calls


def test_trash_failure_asks_then_permanent_delete_on_accept(app, monkeypatch):
    win = app.window
    calls = _fail_trash(monkeypatch)
    plan, path = _trash_plan(app.home, "a.bin")
    win.clean_plan(plan)
    assert iterate_until(lambda: _dialog_with("Delete Permanently") is not None, 20)
    assert calls == [path] and os.path.exists(path)    # trash failed, nothing was deleted behind the user's back
    next(b for b in _buttons(_dialog_with("Delete Permanently")) if isinstance(b, Gtk.Button)
         and b.get_label() == "Delete Permanently").emit("clicked")
    assert iterate_until(lambda: not os.path.exists(path) and not win.cleaning, 20)
    assert calls == [path]                             # the second run deleted, it did not re-trash


def test_trash_failure_keeps_file_when_user_cancels(app, monkeypatch):
    win = app.window
    _fail_trash(monkeypatch)
    plan, path = _trash_plan(app.home, "b.bin")
    win.clean_plan(plan)
    assert iterate_until(lambda: _dialog_with("Delete Permanently") is not None, 20)
    next(b for b in _buttons(_dialog_with("Delete Permanently")) if isinstance(b, Gtk.Button)
         and b.get_label() == "Cancel").emit("clicked")
    pump(0.5)
    assert os.path.exists(path) and not win.cleaning and not _dialogs()


# ------------------------------------------------------------ G-08: scan / clean mutual exclusion
def test_scan_refused_while_cleaning_and_clean_refused_while_scanning(app, monkeypatch):
    from headroom.core.models import CleanPlan
    win = app.window
    submitted, toasts = [], []
    monkeypatch.setattr(win, "submit", lambda fn, budgeted=True: submitted.append(fn))
    monkeypatch.setattr(win, "toast", toasts.append)
    monkeypatch.setattr(win, "cleaning", True)
    win.start_scan()
    assert win.scanning is False and submitted == []
    win.update_totals()
    assert not win.scan_btn.get_sensitive()            # the Scan button is disabled while cleaning
    monkeypatch.setattr(win, "cleaning", False)
    monkeypatch.setattr(win, "scanning", True)
    win.clean_plan(CleanPlan([], dry_run=True))
    assert win.cleaning is False and submitted == []
    assert toasts == ["Wait for the current scan to finish"]


# ------------------------------------------------ G-08: pre-selection excludes running apps
def test_preselection_excludes_safe_items_of_a_running_app(app, monkeypatch):
    from headroom.core.models import CleanerDef, Option, ScanResult
    win = app.window
    _fresh_state(win, monkeypatch)
    opt = Option(id="flow.cache", label="C", description="", rating="safe")
    cleaner = CleanerDef(id="flow", label="Flow", category="test-only", options=[opt])
    row = ScanResult(key="flow.cache", option=opt, cleaner=cleaner, label="C", size=10, size_known=True,
                      commands=[["true"]])
    win._on_cleaner(cleaner, [row], True)              # the cleaner's app is running
    assert win.selected == set()
    win.select_all_safe()
    assert win.selected == set()
    win.running["flow"] = False                        # same row, app closed
    win.select_all_safe()
    assert win.selected == {"flow.cache"}
    fresh = ScanResult(key="flow.other", option=opt, cleaner=cleaner, label="O", size=10, size_known=True,
                       commands=[["true"]])
    win._on_cleaner(cleaner, [row, fresh], False)      # first seen while not running: pre-selected
    assert "flow.other" in win.selected
    win.update_totals()


# ------------------------------------------------------------ G-09: single instance
def test_fixed_app_id_and_default_flags():
    from headroom import APP_ID
    from headroom.app import HeadroomApplication
    a = HeadroomApplication(None)
    assert APP_ID == "io.github.kdcllc.Headroom"
    assert a.get_application_id() == APP_ID
    assert a.get_flags() == Gio.ApplicationFlags.FLAGS_NONE
    assert not a.get_flags() & Gio.ApplicationFlags.NON_UNIQUE


SECOND_LAUNCH_SCRIPT = r'''
import json, os, subprocess, sys, time
role, marker, root = sys.argv[1], sys.argv[2], sys.argv[3]
sys.path.insert(0, root)
if role == "main":
    env = dict(os.environ)
    prim = subprocess.Popen([sys.executable, "-B", __file__, "primary", marker, root], env=env)
    end = time.time() + 30
    while time.time() < end and not (os.path.exists(marker) and open(marker).read().strip()):
        time.sleep(0.05)
    sec = subprocess.run([sys.executable, "-B", __file__, "second", marker, root], env=env,
                         timeout=30, shell=False, check=False)
    prim_rc = prim.wait(timeout=30)
    lines = open(marker).read().split()
    print(json.dumps({"primary_pid": prim.pid, "second_rc": sec.returncode,
                      "primary_rc": prim_rc, "lines": lines}))
    sys.exit(0)
import gi
gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1")
from gi.repository import GLib
from headroom.app import HeadroomApplication

class App(HeadroomApplication):
    def do_activate(self):
        with open(marker, "a") as fh:
            fh.write(f"{os.getpid()}\n")
        if role == "primary":
            self.hold()
            def check():
                if len(open(marker).read().split()) >= 2:
                    self.quit()
                    return False
                return True
            GLib.timeout_add(100, check)
        else:
            raise SystemExit("second instance must not activate locally")

app = App(None)
sys.exit(app.run([sys.argv[0]]))
'''


def test_second_launch_is_handled_by_the_running_instance(tmp_path):
    fake = tmp_path / "home"
    fake.mkdir()
    marker = tmp_path / "activations"
    script = tmp_path / "second_launch.py"
    script.write_text(SECOND_LAUNCH_SCRIPT)
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "LANG": "C", "LC_ALL": "C",
           "HOME": str(fake), "XDG_RUNTIME_DIR": str(tmp_path), "GSETTINGS_BACKEND": "memory",
           "NO_AT_BRIDGE": "1", "GDK_BACKEND": os.environ.get("GDK_BACKEND", "x11"),
           "DISPLAY": os.environ.get("DISPLAY", ""), "PYTHONDONTWRITEBYTECODE": "1"}
    conf = os.path.join(ROOT, "tests", "ui", "dbus-session.conf")
    cp = subprocess.run(["dbus-run-session", f"--config-file={conf}", "--", sys.executable, "-B",
                         str(script), "main", str(marker), ROOT],
                        env=env, capture_output=True, text=True, timeout=120, shell=False, check=False)
    assert cp.returncode == 0, cp.stderr
    out = json.loads(cp.stdout.strip().splitlines()[-1])
    assert out["second_rc"] == 0 and out["primary_rc"] == 0
    # two activations, both executed by the one running (primary) process
    assert out["lines"] == [str(out["primary_pid"])] * 2
