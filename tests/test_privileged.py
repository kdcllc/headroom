import json
import os
import subprocess
import xml.etree.ElementTree as ET

import pytest

from headroom.infrastructure import privileged

POLICY = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data", "io.github.kdcllc.Headroom.policy"
)


def _fake_helper(monkeypatch, lines):
    out = "\n".join(json.dumps(x) if isinstance(x, dict) else x for x in lines)
    monkeypatch.setattr(privileged, "_invoke", lambda args, stdin: subprocess.CompletedProcess(args, 0, out, ""))


LINES = [
    {"id": "apt.clean", "size_bytes": 5},
    {"id": "snap.retain", "value": 3},
    {"id": "timeshift.info", "value": {"snapshots": 2, "device": "sda1", "free_bytes": None}},
    "not json",
    {"size_bytes": 9},
    {"id": "x", "size_bytes": "big"},
]


def test_scan_sizes_keeps_int_contract(monkeypatch):
    _fake_helper(monkeypatch, LINES)
    assert privileged.scan_sizes() == {"apt.clean": 5}


def test_scan_all_returns_non_size_values(monkeypatch):
    _fake_helper(monkeypatch, LINES)
    sizes, values = privileged.scan_all()
    assert sizes == {"apt.clean": 5}
    # fmt: off
    assert values == {"snap.retain": 3,
                      "timeshift.info": {"snapshots": 2, "device": "sda1", "free_bytes": None}}
    # fmt: on


def _capture_pkexec(monkeypatch, returncode=0, stdout="", stderr=""):
    calls = []

    def fake(argv, **kw):
        calls.append((argv, kw))
        return subprocess.CompletedProcess(argv, returncode, stdout, stderr)

    monkeypatch.setattr(privileged, "helper_installed", lambda path=privileged.HELPER_PATH: True)
    monkeypatch.setattr(privileged.subprocess, "run", fake)
    return calls


def test_run_plan_invokes_pkexec_once_with_plan_on_stdin(monkeypatch):
    out = json.dumps({"id": "apt.clean", "ok": True, "freed_bytes": 5, "stderr_tail": ""})
    calls = _capture_pkexec(monkeypatch, 0, out + "\n")
    lines = privileged.run_plan([{"id": "apt.clean"}, {"id": "journal.vacuum", "size_mb": 250, "evil": "x; rm"}])
    assert lines == [json.loads(out)]
    ((argv, kw),) = calls  # exactly one pkexec for the whole batch
    assert argv == ["/usr/bin/pkexec", privileged.HELPER_PATH, "--plan-stdin"]
    # fmt: off
    assert json.loads(kw["input"]) == {"actions": [{"id": "apt.clean"},
                                                   {"id": "journal.vacuum", "size_mb": 250}]}
    # fmt: on
    assert kw["shell"] is False and kw["timeout"] == privileged.TIMEOUT
    assert kw["env"]["PATH"] == "/usr/sbin:/usr/bin:/sbin:/bin" and kw["env"]["LANG"] == "C"


def test_scan_all_runs_scan_mode_without_stdin(monkeypatch):
    out = json.dumps({"id": "apt.clean", "size_bytes": 11}) + "\n" + json.dumps({"id": "snap.retain", "value": 4})
    calls = _capture_pkexec(monkeypatch, 0, out)
    assert privileged.scan_all() == ({"apt.clean": 11}, {"snap.retain": 4})
    ((argv, kw),) = calls
    assert argv == ["/usr/bin/pkexec", privileged.HELPER_PATH, "--scan"] and kw["input"] is None


@pytest.mark.parametrize(
    "code,cls,text", [(126, privileged.AuthCancelled, "cancelled"), (127, privileged.AuthCancelled, "not authorized")]
)
def test_pkexec_dismissal_codes_raise_auth_cancelled(monkeypatch, code, cls, text):
    _capture_pkexec(monkeypatch, code)
    with pytest.raises(cls) as ei:
        privileged.run_plan([{"id": "apt.clean"}])
    assert text in ei.value.english


def test_run_plan_timeout_and_helper_failure_without_output(monkeypatch):
    def boom(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 1)

    monkeypatch.setattr(privileged, "helper_installed", lambda path=privileged.HELPER_PATH: True)
    monkeypatch.setattr(privileged.subprocess, "run", boom)
    with pytest.raises(privileged.HelperError, match="timed out"):
        privileged.run_plan([{"id": "apt.clean"}])
    _capture_pkexec(monkeypatch, 2, "", "plan rejected")
    with pytest.raises(privileged.HelperError) as ei:
        privileged.run_plan([{"id": "apt.clean"}])
    assert "2" in ei.value.english and "plan rejected" in ei.value.english


def test_run_plan_returncode_1_with_lines_returns_them(monkeypatch):
    _capture_pkexec(monkeypatch, 1, json.dumps({"id": "apt.clean", "ok": False}))
    assert privileged.run_plan([{"id": "apt.clean"}]) == [{"id": "apt.clean", "ok": False}]


def test_missing_helper_never_spawns_pkexec(monkeypatch):
    monkeypatch.setattr(privileged, "helper_installed", lambda path=privileged.HELPER_PATH: False)
    monkeypatch.setattr(privileged.subprocess, "run", lambda *a, **k: pytest.fail("pkexec must not run"))
    for call in (lambda: privileged.run_plan([{"id": "apt.clean"}]), privileged.scan_sizes):
        with pytest.raises(privileged.HelperError, match="not installed"):
            call()


def test_helper_installed_refuses_user_owned_and_missing(tmp_path):
    script = tmp_path / "headroom-helper"
    script.write_text("#!/bin/sh\n")
    assert privileged.helper_installed(str(script)) is False  # owned by the test user, not root
    assert privileged.helper_installed(str(tmp_path / "absent")) is False


def test_polkit_policy_values():
    root = ET.parse(POLICY).getroot()
    (action,) = root.findall("action")
    assert action.get("id") == "io.github.kdcllc.Headroom.run-helper"
    exec_path = [a.text for a in action.findall("annotate") if a.get("key") == "org.freedesktop.policykit.exec.path"]
    assert exec_path == [privileged.HELPER_PATH]
    d = {c.tag: c.text for c in action.find("defaults")}
    assert d == {"allow_any": "no", "allow_inactive": "no", "allow_active": "auth_admin_keep"}


def test_root_sizes_from_scan_reach_scan_results(home, policy, monkeypatch):
    from headroom.infrastructure.registry import default_data_dir, load_registry
    from headroom.infrastructure.scanner import ScanContext, scan_option

    _fake_helper(monkeypatch, [{"id": "journal.vacuum", "size_bytes": 123456}])
    reg = load_registry(default_data_dir(), custom_dir="", discover=False, strict=True)
    opt = reg.option("journal.vacuum")
    sizes, values = privileged.scan_all()
    (r,) = scan_option(
        opt,
        reg.cleaner("system"),
        ScanContext(policy=policy, helper_available=True, root_sizes=sizes, root_values=values),
    )
    assert r.size == 123456 and r.root_actions and not r.unavailable


def test_helper_missing_message_is_shown_instead_of_root_actions(home, policy):
    from headroom.infrastructure.registry import default_data_dir, load_registry
    from headroom.infrastructure.scanner import HELPER_MISSING, ScanContext, scan_option

    reg = load_registry(default_data_dir(), custom_dir="", discover=False, strict=True)
    (r,) = scan_option(
        reg.option("journal.vacuum"), reg.cleaner("system"), ScanContext(policy=policy, helper_available=False)
    )
    assert r.unavailable == HELPER_MISSING
    assert "install-helper" in r.unavailable and ".deb" in r.unavailable


# ---------------------------------------------------------------- run_self_update
def test_run_self_update_invokes_pkexec_self_update_without_stdin(monkeypatch):
    line = {"id": "self.update", "ok": True, "version": "9.0.0", "previous": "1.0.0", "stderr_tail": ""}
    calls = _capture_pkexec(monkeypatch, 0, json.dumps(line) + "\n")
    assert privileged.run_self_update() == line
    ((argv, kw),) = calls
    assert argv == ["/usr/bin/pkexec", privileged.HELPER_PATH, "--self-update"]
    assert kw["input"] is None and kw["shell"] is False


def test_run_self_update_returns_failure_line_on_exit_1(monkeypatch):
    line = {"id": "self.update", "ok": False, "error": "checksum mismatch"}
    _capture_pkexec(monkeypatch, 1, "garbage\n" + json.dumps(line))
    assert privileged.run_self_update() == line


def test_run_self_update_without_line_raises_helper_error(monkeypatch):
    _capture_pkexec(monkeypatch, 2, "", "boom")
    with pytest.raises(privileged.HelperError) as ei:
        privileged.run_self_update()
    assert "2" in ei.value.english and "boom" in ei.value.english


def test_run_self_update_ignores_lines_with_other_ids(monkeypatch):
    _capture_pkexec(monkeypatch, 0, json.dumps({"id": "other", "ok": True}))
    with pytest.raises(privileged.HelperError):
        privileged.run_self_update()


def test_run_self_update_dismissed_prompt_is_auth_cancelled(monkeypatch):
    _capture_pkexec(monkeypatch, 126)
    with pytest.raises(privileged.AuthCancelled):
        privileged.run_self_update()
