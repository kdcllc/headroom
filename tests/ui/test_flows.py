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
        monkeypatch.setattr(win.session, name, type(getattr(win.session, name))())


def _busy_row():
    from headroom.domain.models import CleanerDef, Option, ScanResult
    from headroom.infrastructure import procs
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
    from headroom.infrastructure import backend
    from headroom.interfaces.gtk.window import MainWindow
    row, proc = _busy_row()
    monkeypatch.setattr(backend.procs, "iter_procs", lambda *a, **k: iter([proc]))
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
    from headroom.infrastructure import backend
    from headroom.interfaces.gtk.window import MainWindow
    row, proc = _busy_row()
    running = [proc]
    monkeypatch.setattr(backend.procs, "iter_procs", lambda *a, **k: iter(list(running)))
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
    from headroom.domain.models import CleanerDef, CleanPlan, Entry, Option, PlanItem, ScanResult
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
    from headroom.infrastructure import trash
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
    from headroom.domain.models import CleanPlan
    win = app.window
    submitted, toasts = [], []
    monkeypatch.setattr(win, "submit", lambda fn, budgeted=True: submitted.append(fn))
    monkeypatch.setattr(win, "toast", toasts.append)
    monkeypatch.setattr(win.session, "cleaning", True)
    win.start_scan()
    assert win.scanning is False and submitted == []
    win.update_totals()
    assert not win.scan_btn.get_sensitive()            # the Scan button is disabled while cleaning
    monkeypatch.setattr(win.session, "cleaning", False)
    monkeypatch.setattr(win.session, "scanning", True)
    win.clean_plan(CleanPlan([], dry_run=True))
    assert win.cleaning is False and submitted == []
    assert toasts == ["Wait for the current scan to finish"]


# ------------------------------------------------ G-08: pre-selection excludes running apps
def test_preselection_excludes_safe_items_of_a_running_app(app, monkeypatch):
    from headroom.domain.models import CleanerDef, Option, ScanResult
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
    from headroom.interfaces.app import HeadroomApplication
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
from headroom.interfaces.app import HeadroomApplication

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


# ------------------------------------------------ task 17c: delete wording, results after Trash, stale toasts
def _wording_plan(home, *, user_delete=0, user_trash=0, cache_delete=0, rating="caution"):
    """A non-dry-run plan with the given numbers of entries per kind (fake HOME, nothing is touched)."""
    from headroom.domain.models import CleanerDef, CleanPlan, Entry, Option, PlanItem, ScanResult
    items = []
    for cat, key, action, n in (("Finder", "w.user", "delete", user_delete),
                                ("Finder", "w.trash", "trash", user_trash),
                                ("test-only", "w.cache", "delete", cache_delete)):
        if not n:
            continue
        opt = Option(id=key, label=key, description="", rating=rating)
        c = CleanerDef(id=key, label=key, category=cat, options=[opt])
        root = os.path.join(home, "w-" + key)
        entries = [Entry(path=f"{root}/f{i}", root=root, kind="file", size=1000, action=action)
                   for i in range(n)]
        res = ScanResult(key=key, option=opt, cleaner=c, label=key, size=1000 * n)
        items.append(PlanItem(res, entries, [], []))
    return CleanPlan(items, dry_run=False)


def _confirm_texts(win, plan):
    """(body, checkbox labels, Delete button) of confirm_clean for *plan*; the dialog is cancelled."""
    from headroom.interfaces.gtk.confirm import confirm_clean
    ran = []
    dlg = confirm_clean(win, plan, lambda: ran.append(1))
    pump(0.2)
    body = dlg.get_property("secondary-text")
    boxes = [b.get_label() for b in _buttons(dlg) if isinstance(b, Gtk.CheckButton)]
    go = next(b for b in _buttons(dlg) if isinstance(b, Gtk.Button) and b.get_label() == "Delete")
    sensitive_before = go.get_sensitive()
    for b in _buttons(dlg):
        if isinstance(b, Gtk.CheckButton):
            b.set_active(True)
    sensitive_after = go.get_sensitive()
    dlg.response(Gtk.ResponseType.CANCEL)
    pump(0.2)
    assert not ran
    return body, boxes, (sensitive_before, sensitive_after)


CACHE_LINE = "Deleted caches cannot be restored."
CACHE_BOX = "I understand these items will be rebuilt/re-downloaded or reset state"
FILES_LINE = "permanently deleted and cannot be recovered"
FILES_BOX = "I understand these files will be permanently deleted"


def test_confirm_wording_cache_only_is_unchanged(app):
    body, boxes, gate = _confirm_texts(app.window, _wording_plan(app.home, cache_delete=2))
    assert CACHE_LINE in body and FILES_LINE not in body
    assert boxes == [CACHE_BOX] and gate == (False, True)


def test_confirm_wording_user_files_permanent_delete(app):
    body, boxes, gate = _confirm_texts(app.window, _wording_plan(app.home, user_delete=3))
    assert "3 files (3.0\u00a0kB) will be permanently deleted and cannot be recovered." in body
    assert CACHE_LINE not in body
    assert boxes == [FILES_BOX] and gate == (False, True)
    body, boxes, _gate = _confirm_texts(app.window, _wording_plan(app.home, user_delete=1, rating="safe"))
    assert "1 file (1.0\u00a0kB)" in body and boxes == [FILES_BOX]   # even a safe-rated plan needs the box


def test_confirm_wording_mixed_plan_keeps_both(app):
    body, boxes, gate = _confirm_texts(app.window, _wording_plan(app.home, user_delete=2, cache_delete=1))
    assert CACHE_LINE in body and "2 files" in body and FILES_LINE in body
    assert sorted(boxes) == sorted([CACHE_BOX, FILES_BOX]) and gate == (False, True)


def test_confirm_wording_trash_moves_keep_todays_text(app):
    body, boxes, _gate = _confirm_texts(app.window, _wording_plan(app.home, user_trash=2))
    assert "2 user files will be moved to the Trash." in body
    assert CACHE_LINE in body and FILES_LINE not in body and boxes == [CACHE_BOX]
    body, boxes, _gate = _confirm_texts(app.window, _wording_plan(app.home, user_trash=1, user_delete=1))
    assert "moved to the Trash" in body and FILES_LINE in body and boxes == [FILES_BOX]


def _report(plan, trashed_keys):
    """A finished report for *plan*: items in *trashed_keys* were moved to a fake Trash, the rest deleted."""
    from headroom.domain.models import CleanReport, ItemResult
    rep = CleanReport(dry_run=False)
    for it in plan.items:
        rep.items.append(ItemResult(key=it.result.key, label=it.result.label, freed=it.size, deleted=len(it.entries)))
        if it.result.key in trashed_keys:
            rep.trashed += [(e.path, "/fake-trash/" + os.path.basename(e.path)) for e in it.entries]
    return rep


def _rows(win):
    out, row = [], win.result_view.list.get_first_child()
    while row is not None:
        out.append(row.get_subtitle())
        row = row.get_next_sibling()
    return out


def test_result_page_after_trash_move(app):
    win = app.window
    plan = _wording_plan(app.home, user_trash=2)
    win.result_view.show(_report(plan, {"w.trash"}), plan)
    page = win.result_view.page
    assert page.get_title().startswith("Moved 2.0") and "to the Trash" in page.get_title()
    assert "Permanent deletions cannot be undone" not in page.get_description()
    assert _rows(win) == ["moved to Trash"]


def test_result_page_mixed_and_deleted_runs(app):
    win = app.window
    plan = _wording_plan(app.home, user_trash=2, cache_delete=3)
    win.result_view.show(_report(plan, {"w.trash"}), plan)
    page = win.result_view.page
    desc = page.get_description()
    assert page.get_title().startswith("Freed 5.0")
    assert "Moved 2.0" in desc and "permanently deleted 3.0" in desc and "Permanent deletions cannot be undone" in desc
    assert sorted(_rows(win)) == ["done", "moved to Trash"]
    plan = _wording_plan(app.home, cache_delete=1)
    win.result_view.show(_report(plan, set()), plan)
    assert page.get_title().startswith("Freed 1.0") and "Permanent deletions cannot be undone" in page.get_description()


def test_finish_toast_after_trash_offers_undo(app):
    win = app.window
    win._dismiss_toasts()
    pump(0.6)
    plan = _wording_plan(app.home, user_trash=2)
    win._last_report, win._last_plan, win._return_page = _report(plan, {"w.trash"}), plan, "overview"
    win._leave_result()
    pump(0.3)
    toast = win.live_toasts()[0]
    assert toast.get_title() == "Moved 2 items to Trash" and toast.get_button_label() == "Undo"
    win._dismiss_toasts()
    pump(0.6)
    plan = _wording_plan(app.home, user_trash=1, cache_delete=1)
    win._last_report, win._last_plan = _report(plan, {"w.trash"}), plan
    win._leave_result()
    pump(0.3)
    toast = win.live_toasts()[0]
    assert toast.get_title().startswith("Freed 2.0") and "1 item moved to Trash" in toast.get_title()
    assert toast.get_button_label() == "Undo"
    win._dismiss_toasts()
    pump(0.6)


def test_toasts_are_cleared_before_confirm_toggle_and_results(app, monkeypatch):
    """scan -> page -> Clean (the QA driver sequence) leaves no stale toast and no Adwaita CRITICAL."""
    from gi.repository import GLib
    win = app.window
    msgs = []
    hid = GLib.log_set_handler("Adwaita", GLib.LogLevelFlags.LEVEL_CRITICAL,
                               lambda domain, level, msg: msgs.append(msg))
    was_dry = win.config["dry_run"]
    try:
        monkeypatch.setitem(win.config, "dry_run", True)
        win.dry_toggle.set_active(True)
        win.start_scan()
        assert iterate_until(lambda: not win.scanning, 60)
        win.show_page("Code Editors")                     # straight after the scan toast, no pause
        pump(0.5)
        assert win.live_toasts() == []
        monkeypatch.setattr(win, "_guard", lambda results, then: then(set()))
        win.toast("old toast over the confirm")
        pump(0.3)
        win.on_clean()
        pump(0.5)
        assert win.live_toasts() == []                    # opening the confirm cleared it
        dlg = _dialog_with("Simulate")
        assert dlg is not None
        win.toast("old toast over the toggle")
        pump(0.3)
        win.dry_toggle.set_active(not win.dry_toggle.get_active())
        win.dry_toggle.set_active(not win.dry_toggle.get_active())
        pump(0.5)
        assert win.live_toasts() == []                    # changing the toggle cleared it
        next(b for b in _buttons(dlg) if isinstance(b, Gtk.Button) and b.get_label() == "Simulate").emit("clicked")
        win.toast("old toast over the progress")
        assert iterate_until(lambda: not win.cleaning, 60)
        assert win.content.get_visible_child_name() == "result"
        pump(0.5)
        assert win.live_toasts() == []                    # the results page shows no old toast
        win._leave_result()
        pump(0.5)
    finally:
        win.dry_toggle.set_active(was_dry)
        pump(0.3)
        GLib.log_remove_handler("Adwaita", hid)
    assert [m for m in msgs if "AdwToastOverlay" in m] == []
