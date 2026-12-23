import io
import json
import os
import time

import pytest

from .conftest import HELPER, fixture_text, write


def test_helper_is_stdlib_only():
    import ast
    import sys
    src = open(HELPER).read()
    imported = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert imported <= set(sys.stdlib_module_names), imported - set(sys.stdlib_module_names)
    assert "shell=True" not in src


@pytest.mark.parametrize("plan,msg", [
    ({"actions": [{"id": "rm -rf /"}]}, "unknown action"),
    ({"actions": [{"id": "apt.clean; reboot"}]}, "unknown action"),
    ({"actions": [{"id": "apt.clean", "path": "/etc"}]}, "unexpected parameter"),
    ({"actions": [{"id": "journal.vacuum", "size_mb": 1}]}, "out of range"),
    ({"actions": [{"id": "journal.vacuum", "size_mb": 10**9}]}, "out of range"),
    ({"actions": [{"id": "journal.vacuum", "size_mb": "200; rm -rf /"}]}, "must be an integer"),
    ({"actions": [{"id": "journal.vacuum", "size_mb": True}]}, "must be an integer"),
    ({"actions": [{"id": "snap.retain", "value": 1}]}, "out of range"),
    ({"actions": [{"id": "docker.volumes", "all": 1}]}, "must be a boolean"),
    ({"actions": [{"id": "apt.clean"}, {"id": "apt.clean"}]}, "duplicate"),
    ({"actions": []}, "non-empty"),
    ({"actions": [{"id": "apt.clean"}], "extra": "/bin/sh"}, "only 'actions'"),
    ({"actions": [{"id": "crash.var"}] * 40}, "non-empty"),
    (["apt.clean"], "only 'actions'"),
    ({"actions": ["apt.clean"]}, "string id"),
])
def test_validate_rejects(helper, plan, msg):
    with pytest.raises(helper.PlanError, match=msg):
        helper.validate_plan(plan)


def test_validate_defaults(helper):
    plan = helper.validate_plan({"actions": [{"id": "journal.vacuum", "size_mb": 300},
                                             {"id": "apt.clean"}]})
    assert plan == [("journal.vacuum", {"size_mb": 300, "days": 14}), ("apt.clean", {})]


def test_main_requires_root(helper, monkeypatch, capsys):
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    assert helper.main(["--plan-stdin"]) == 2
    assert helper.main(["--bogus"]) == 2


def test_main_rejects_bad_plan_before_running(helper, monkeypatch, capsys):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(os, "chdir", lambda p: None)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"actions": [{"id": "x"}]})))
    assert helper.main(["--plan-stdin"]) == 2
    assert helper.calls == []
    out = json.loads(capsys.readouterr().out)
    assert out["ok"] is False


def test_main_runs_plan_with_fixed_argv(helper, monkeypatch, capsys):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(os, "chdir", lambda p: None)
    monkeypatch.setattr(helper, "APT_ARCHIVES", "/nonexistent")
    plan = {"actions": [{"id": "apt.clean"}, {"id": "snap.retain", "value": 3},
                        {"id": "journal.vacuum", "size_mb": 250, "days": 7}]}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(plan)))
    assert helper.main(["--plan-stdin"]) == 0
    assert ["apt-get", "clean"] in helper.calls
    assert ["snap", "set", "system", "refresh.retain=3"] in helper.calls
    assert ["journalctl", "--vacuum-size=250M"] in helper.calls
    assert ["journalctl", "--vacuum-time=7d"] in helper.calls
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert [x["id"] for x in lines] == ["apt.clean", "snap.retain", "journal.vacuum"]
    assert all(set(x) >= {"id", "ok", "freed_bytes", "stderr_tail"} for x in lines)


def test_autoremove_refuses_running_kernel(helper, monkeypatch):
    sim = fixture_text("apt_autoremove_kernels.txt")
    monkeypatch.setattr(helper, "run", lambda argv, **k: (0, sim, "") if "-s" in argv else (0, "", ""))
    monkeypatch.setattr(os, "uname", lambda: os.uname_result(("Linux", "h", "5.15.0-88-generic", "", "x86_64")))
    r = helper.act_apt_autoremove({})
    assert not r["ok"] and "running kernel" in r["stderr_tail"]


def test_autoremove_runs_when_safe(helper, monkeypatch):
    sim = fixture_text("apt_autoremove_kernels.txt")
    calls = []

    def run(argv, **k):
        calls.append(argv)
        if "-s" in argv:
            return 0, sim, ""
        if argv[0] == "dpkg-query":
            return 0, "1000\n2000\n", ""
        return 0, "", ""
    monkeypatch.setattr(helper, "run", run)
    monkeypatch.setattr(os, "uname", lambda: os.uname_result(("Linux", "h", "5.15.0-91-generic", "", "x86_64")))
    r = helper.act_apt_autoremove({})
    assert r["ok"] and r["freed_bytes"] == 3000 * 1024
    assert calls[-1] == ["apt-get", "-y", "autoremove", "--purge"]


def test_snap_disabled(helper, monkeypatch, tmp_path):
    out = fixture_text("snap_list_all.txt")
    calls = []

    def run(argv, **k):
        calls.append(argv)
        return (0, out, "") if argv[:2] == ["snap", "list"] else (0, "", "")
    monkeypatch.setattr(helper, "run", run)
    monkeypatch.setattr(helper, "SNAPS_DIR", str(tmp_path))
    write(tmp_path / "brave_692.snap", b"x" * 8192)
    r = helper.act_snap_disabled({})
    assert ["snap", "remove", "brave", "--revision=692"] in calls
    assert r["ok"] and r["freed_bytes"] >= 8192
    assert all(c[0] == "snap" for c in calls)


def test_tmp_cleaning_is_safe(helper, monkeypatch, tmp_path):
    root = tmp_path / "tmp"
    old = time.time() - 40 * 86400
    write(root / "old.txt", b"x" * 100, mtime=old)
    write(root / "new.txt", b"x" * 100)
    write(root / "sub" / "old2", b"x", mtime=old)
    write(root / "systemd-private-abc" / "old", b"x", mtime=old)
    write(root / ".X11-unix" / "X0", b"x", mtime=old)
    outside = tmp_path / "precious"
    write(outside / "old", b"keep", mtime=old)
    os.symlink(outside, root / "evil-link")
    os.utime(root / "sub", (old, old))
    monkeypatch.setattr(helper, "TMP", str(root))
    monkeypatch.setattr(helper, "open_files", lambda: set())
    r = helper.act_tmp_tmp({"days": 10})
    assert r["ok"]
    assert not (root / "old.txt").exists()
    assert (root / "new.txt").exists()
    assert not (root / "sub").exists()  # emptied old dir removed
    assert (root / "systemd-private-abc" / "old").exists()
    assert (root / ".X11-unix" / "X0").exists()
    assert (outside / "old").read_bytes() == b"keep"
    assert os.path.islink(root / "evil-link")


def test_tmp_skips_open_files(helper, monkeypatch, tmp_path):
    root = tmp_path / "tmp"
    old = time.time() - 40 * 86400
    p = write(root / "inuse", b"x", mtime=old)
    st = os.stat(p)
    monkeypatch.setattr(helper, "TMP", str(root))
    monkeypatch.setattr(helper, "open_files", lambda: {(st.st_dev, st.st_ino)})
    helper.act_tmp_tmp({"days": 10})
    assert os.path.exists(p)


def test_logs_rotated_skips_journal_and_live(helper, monkeypatch, tmp_path):
    log = tmp_path / "log"
    for name in ("syslog", "syslog.1", "syslog.2.gz", "apt/history.log.1.gz", "kern.log.old",
                 "journal/abc/system@x.journal~", "journal/abc/user.gz"):
        write(log / name, b"x" * 100)
    monkeypatch.setattr(helper, "VAR_LOG", str(log))
    r = helper.act_logs_rotated({})
    assert r["ok"] and r["files"] == 4
    assert (log / "syslog").exists()
    assert (log / "journal/abc/user.gz").exists()
    assert not (log / "syslog.2.gz").exists()


def test_truncate_large_never_deletes(helper, monkeypatch, tmp_path):
    log = tmp_path / "log"
    big = log / "runaway.log"
    write(big, b"x")
    with open(big, "r+b") as fh:
        fh.truncate(600 * 1024 * 1024)
    write(log / "small.log", b"x" * 10)
    monkeypatch.setattr(helper, "VAR_LOG", str(log))
    r = helper.act_logs_truncate_large({"threshold_mb": 500})
    assert r["ok"]
    assert big.exists() and big.stat().st_size == 0
    assert (log / "small.log").stat().st_size == 10


def test_clean_children_keep_and_symlink(helper, monkeypatch, tmp_path):
    lists = tmp_path / "lists"
    write(lists / "lock", b"")
    write(lists / "partial" / "x", b"x")
    write(lists / "archive.ubuntu.com_dists_jammy_InRelease", b"x" * 100)
    outside = tmp_path / "outside"
    write(outside / "f", b"keep")
    os.symlink(outside, lists / "link")
    monkeypatch.setattr(helper, "APT_LISTS", str(lists))
    helper.act_apt_lists({})
    assert sorted(os.listdir(lists)) == ["link", "lock", "partial"]
    assert (outside / "f").exists()
    assert ["apt-get", "update"] in helper.calls


def test_open_root_refuses_symlinked_component(helper, tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    os.symlink(real, tmp_path / "link")
    with pytest.raises(OSError):
        helper.open_root(str(tmp_path / "link"))


def test_docker_actions_argv(helper):
    helper.have = lambda tool: True
    helper.act_docker_builder({"all": True, "until_hours": 168})
    helper.act_docker_volumes({"all": False})
    assert ["docker", "builder", "prune", "-f", "--all", "--filter", "until=168h"] in helper.calls
    assert ["docker", "volume", "prune", "-f"] in helper.calls
    assert helper.parse_docker_reclaimed(fixture_text("docker_prune.txt")) == 1_234_000_000


def test_parsers_agree_with_core(helper):
    from headroom.domain import parsers
    for name in ("snap_list_all.txt",):
        assert helper.parse_disabled_snaps(fixture_text(name)) == parsers.disabled_snaps(fixture_text(name))
    j = fixture_text("journalctl_disk_usage.txt")
    assert helper.parse_journal_usage(j) == parsers.parse_journal_usage(j)
    a = fixture_text("apt_autoremove_kernels.txt")
    assert helper.parse_apt_removals(a) == parsers.parse_apt_simulation(a)


def test_execute_continues_after_failure(helper, monkeypatch, capsys):
    def boom(p):
        raise RuntimeError("kaboom")
    monkeypatch.setitem(helper.ACTIONS, "crash.var", boom)
    monkeypatch.setattr(helper, "APT_ARCHIVES", "/nonexistent")
    lines = helper.execute([("crash.var", {}), ("apt.clean", {})])
    assert [line["ok"] for line in lines] == [False, True]


@pytest.mark.parametrize("mb,ok", [(49, False), (50, True), (99, True), (100000, True),
                                   (100001, False)])
def test_journal_cap_bounds(helper, mb, ok):
    plan = {"actions": [{"id": "journal.cap", "max_mb": mb}]}
    if ok:
        assert helper.validate_plan(plan) == [("journal.cap", {"max_mb": mb})]
    else:
        with pytest.raises(helper.PlanError, match="out of range"):
            helper.validate_plan(plan)


ROTATED_KEEP = ("syslog", "syslog.12", "kern.log.xz", "auth.log.bz2", "x.zst", "dpkg.log.2.xz",
                "journal/x.gz", ".hidden.gz")
ROTATED_DELETE = ("a.gz", "a.1", "a.old", "sub/b.gz")


def _fake_var_log(tmp_path, names, size=100):
    log = tmp_path / "log"
    for name in names:
        write(log / name, b"x" * size)
    return log


def test_logs_rotated_matches_spec_set(helper, monkeypatch, tmp_path):
    log = _fake_var_log(tmp_path, ROTATED_DELETE + ROTATED_KEEP)
    monkeypatch.setattr(helper, "VAR_LOG", str(log))
    r = helper.act_logs_rotated({})
    assert r["ok"] and r["files"] == len(ROTATED_DELETE)
    assert not any((log / n).exists() for n in ROTATED_DELETE)
    assert all((log / n).exists() for n in ROTATED_KEEP)


def test_logs_rotated_deletion_set_equals_preview(helper, monkeypatch, tmp_path):
    import json as _json

    from headroom.infrastructure.scanner import safe_glob
    log = _fake_var_log(tmp_path, ROTATED_DELETE + ROTATED_KEEP)
    data = os.path.join(os.path.dirname(HELPER), "..", "data", "cleaners", "system.json")
    with open(data, encoding="utf-8") as fh:
        opt = next(o for c in _json.load(fh) for o in c["options"] if o["id"] == "logs.rotated")
    previewed = set()
    for pattern in opt["probe_paths"]:
        previewed |= {os.path.relpath(m, log) for m in safe_glob(pattern.replace("/var/log", str(log)))}
    previewed = {p for p in previewed if not p.startswith("journal/")}  # helper skips the journal
    monkeypatch.setattr(helper, "VAR_LOG", str(log))
    helper.act_logs_rotated({})
    deleted = {n for n in ROTATED_DELETE + ROTATED_KEEP if not (log / n).exists()}
    assert deleted == previewed == set(ROTATED_DELETE)


def test_truncate_large_leaves_rotated_and_compressed(helper, monkeypatch, tmp_path):
    big = 3 * 1024 * 1024
    names = ("kern.log.xz", "syslog.12", "syslog", "old.log.gz")
    log = _fake_var_log(tmp_path, names, size=big)
    monkeypatch.setattr(helper, "VAR_LOG", str(log))
    r = helper.act_logs_truncate_large({"threshold_mb": 1})
    assert r["ok"]
    assert (log / "syslog").stat().st_size == 0
    for n in ("kern.log.xz", "syslog.12", "old.log.gz"):
        assert (log / n).stat().st_size == big


def _scan_run(monkeypatch, helper, outputs):
    """Mock run(): outputs maps argv tuple -> (rc, out); records timeouts."""
    timeouts = {}

    def fake_run(argv, timeout=1800, extra_env=None):
        timeouts[tuple(argv)] = timeout
        return (*outputs.get(tuple(argv), (1, "")), "")
    monkeypatch.setattr(helper, "run", fake_run)
    monkeypatch.setattr(helper, "have", lambda tool: tool in ("snap", "timeshift"))
    return timeouts


def test_scan_values_snap_retain_and_timeshift(helper, monkeypatch):
    timeouts = _scan_run(monkeypatch, helper, {
        ("snap", "get", "system", "refresh.retain"): (0, fixture_text("snap_get_refresh_retain.txt")),
        ("timeshift", "--list"): (0, fixture_text("timeshift_list.txt")),
    })
    assert helper.scan_values() == [
        {"id": "snap.retain", "value": 3},
        {"id": "timeshift.info", "value": {"snapshots": 2, "device": "sda1 (sda)",
                                           "free_bytes": 35200000000}},
    ]
    assert timeouts[("snap", "get", "system", "refresh.retain")] == 60
    assert timeouts[("timeshift", "--list")] == 60


@pytest.mark.parametrize("rc,out", [(1, ""), (1, "error: no such option"), (0, "garbage\n"), (0, ""),
                                    (0, "Device : Not Selected\n"), (0, "Device : Not Selected\n\nNo snapshots found\n"),
                                    (0, "Device : x\n1 snapshots, 1.2.3 GB free\n"), (0, "²")])
def test_scan_values_failures_yield_nothing(helper, monkeypatch, rc, out):
    _scan_run(monkeypatch, helper, {("snap", "get", "system", "refresh.retain"): (rc, out),
                                    ("timeshift", "--list"): (rc, out)})
    assert helper.scan_values() == []


def test_scan_values_tools_missing(helper, monkeypatch):
    _scan_run(monkeypatch, helper, {})
    monkeypatch.setattr(helper, "have", lambda tool: False)
    assert helper.scan_values() == []
    assert helper.calls == []


def test_scan_emits_values(helper, monkeypatch, tmp_path):
    for name in ("APT_ARCHIVES", "VAR_LOG", "SNAP_CACHE", "VAR_CRASH", "VAR_TMP", "TMP",
                 "MAN_CACHE", "FONT_CACHE", "SNAPS_DIR"):
        monkeypatch.setattr(helper, name, str(tmp_path / "none"))
    monkeypatch.setattr(helper, "COREDUMP_DIRS", ())
    monkeypatch.setattr(helper, "scan_values", lambda: [{"id": "snap.retain", "value": 4}])
    lines = helper.scan()
    assert {"id": "snap.retain", "value": 4} in lines


# ------------------------------------------------ subprocess boundary (G-11)
def test_run_calls_subprocess_with_fixed_argv_and_env(raw_helper, monkeypatch):
    import subprocess
    seen = {}

    def fake(argv, **kw):
        seen["argv"], seen["kw"] = argv, kw
        return subprocess.CompletedProcess(argv, 3, "out", "err")
    monkeypatch.setattr(raw_helper.subprocess, "run", fake)
    monkeypatch.setenv("PATH", "/home/evil/bin")
    monkeypatch.setenv("LANG", "de_DE.UTF-8")
    assert raw_helper.run(["apt-get", "clean"], timeout=42) == (3, "out", "err")
    assert seen["argv"] == ["apt-get", "clean"]
    kw = seen["kw"]
    assert kw["shell"] is False and kw["stdin"] == subprocess.DEVNULL
    assert kw["timeout"] == 42 and kw["capture_output"] is True and kw["check"] is False
    assert kw["env"] == {"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C", "LC_ALL": "C"}


def test_run_extra_env_is_merged_without_mutating_base(raw_helper, monkeypatch):
    import subprocess
    envs = []
    monkeypatch.setattr(raw_helper.subprocess, "run",
                        lambda argv, **kw: envs.append(kw["env"]) or subprocess.CompletedProcess(argv, 0, "", ""))
    raw_helper.run(["apt-get", "-y", "autoremove"], extra_env={"DEBIAN_FRONTEND": "noninteractive"})
    raw_helper.run(["apt-get", "clean"])
    assert envs[0]["DEBIAN_FRONTEND"] == "noninteractive" and envs[0]["LANG"] == "C"
    assert "DEBIAN_FRONTEND" not in envs[1] and "DEBIAN_FRONTEND" not in raw_helper.ENV


@pytest.mark.parametrize("bad", ["apt-get clean", ("apt-get", "clean"), ["apt-get", 3], None])
def test_run_rejects_non_list_argv_before_spawning(raw_helper, monkeypatch, bad):
    monkeypatch.setattr(raw_helper.subprocess, "run",
                        lambda *a, **k: pytest.fail("subprocess must not be reached"))
    with pytest.raises(TypeError, match="list of str"):
        raw_helper.run(bad)


def test_run_maps_timeout_and_oserror_to_failure(raw_helper, monkeypatch):
    import subprocess

    def timeout(argv, **kw):
        raise subprocess.TimeoutExpired(argv, 1)
    monkeypatch.setattr(raw_helper.subprocess, "run", timeout)
    assert raw_helper.run(["x"]) == (-1, "", "timed out")

    def missing(argv, **kw):
        raise FileNotFoundError("no such tool")
    monkeypatch.setattr(raw_helper.subprocess, "run", missing)
    rc, out, err = raw_helper.run(["x"])
    assert rc == -1 and "no such tool" in err


# ------------------------------------------------ --scan mode (G-13)
def test_main_scan_prints_one_json_line_per_item(helper, monkeypatch, capsys):
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(os, "chdir", lambda p: None)
    monkeypatch.setattr(helper, "scan", lambda: [{"id": "apt.clean", "size_bytes": 7},
                                                 {"id": "snap.retain", "value": 3}])
    assert helper.main(["--scan"]) == 0
    lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
    assert lines == [{"id": "apt.clean", "size_bytes": 7}, {"id": "snap.retain", "value": 3}]


def test_main_scan_requires_root_and_never_reads_stdin(helper, monkeypatch, capsys):
    monkeypatch.setattr(os, "geteuid", lambda: 1000)
    monkeypatch.setattr(helper, "scan", lambda: pytest.fail("scan must not run unprivileged"))
    assert helper.main(["--scan"]) == 2
    assert "must run as root" in capsys.readouterr().err
    assert helper.main(["--scan", "--plan-stdin"]) == 2


def test_scan_sizes_every_sizer_and_docker_df(helper, monkeypatch, tmp_path):
    for name in ("APT_ARCHIVES", "SNAPS_DIR", "SNAP_CACHE", "VAR_CRASH", "VAR_TMP", "TMP", "FONT_CACHE"):
        monkeypatch.setattr(helper, name, str(tmp_path / "none"))
    write(tmp_path / "var" / "log" / "a.log.gz", b"x" * 20000)
    write(tmp_path / "man" / "m", b"x" * 20000)
    monkeypatch.setattr(helper, "VAR_LOG", str(tmp_path / "var" / "log"))
    monkeypatch.setattr(helper, "MAN_CACHE", str(tmp_path / "man"))
    monkeypatch.setattr(helper, "COREDUMP_DIRS", ())
    monkeypatch.setattr(helper, "scan_values", lambda: [])
    monkeypatch.setattr(helper, "have", lambda tool: tool == "docker")

    def fake_run(argv, timeout=1800, extra_env=None):
        if argv[:2] == ["journalctl", "--disk-usage"]:
            return 0, fixture_text("journalctl_disk_usage.txt"), ""
        if argv[:3] == ["docker", "system", "df"]:
            return 0, fixture_text("docker_system_df.jsonl"), ""
        return 1, "", ""
    monkeypatch.setattr(helper, "run", fake_run)
    sizes = {x["id"]: x["size_bytes"] for x in helper.scan()}
    assert sizes["logs.rotated"] >= 20000 and sizes["cache.man"] >= 20000
    assert sizes["journal.vacuum"] == helper.parse_journal_usage(fixture_text("journalctl_disk_usage.txt")) > 0
    assert {"docker.builder", "docker.system", "docker.images_all", "docker.volumes"} <= set(sizes)
    assert sizes["docker.images_all"] > 0
    assert all(isinstance(v, int) for v in sizes.values())
