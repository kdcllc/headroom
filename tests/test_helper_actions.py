"""One behaviour test per pre-existing helper action (G-14). All roots are temp dirs; run() is mocked."""
import os
import time

from .conftest import write

DAY = 86400


def _old(days):
    return time.time() - days * DAY


def test_apt_autoclean_argv_and_freed_bytes(helper, monkeypatch, tmp_path):
    arch = tmp_path / "archives"
    deb = write(arch / "old.deb", b"x" * 40000)
    monkeypatch.setattr(helper, "APT_ARCHIVES", str(arch))
    helper.run = lambda argv, timeout=1800, extra_env=None: (helper.calls.append(argv), os.unlink(deb), (0, "", ""))[2]
    r = helper.act_apt_autoclean({})
    assert helper.calls == [["apt-get", "autoclean"]]
    assert r["id"] == "apt.autoclean" and r["ok"] and r["freed_bytes"] >= 40000


def test_apt_autoclean_failure_reports_stderr(helper, monkeypatch, tmp_path):
    monkeypatch.setattr(helper, "APT_ARCHIVES", str(tmp_path / "none"))
    helper.run = lambda argv, **k: (100, "", "E: lock held")
    r = helper.act_apt_autoclean({})
    assert not r["ok"] and r["freed_bytes"] == 0 and "lock held" in r["stderr_tail"]


def test_journal_cap_writes_dropin_and_restarts_journald(helper, monkeypatch, tmp_path):
    drop = tmp_path / "journald.conf.d" / "50-headroom.conf"
    monkeypatch.setattr(helper, "JOURNALD_DROPIN", str(drop))
    r = helper.act_journal_cap({"max_mb": 300})
    assert r["ok"] and r["id"] == "journal.cap"
    assert drop.read_text() == "# Written by Headroom\n[Journal]\nSystemMaxUse=300M\n"
    assert (drop.stat().st_mode & 0o777) == 0o644
    assert helper.calls == [["systemctl", "restart", "systemd-journald"]]
    assert [p.name for p in drop.parent.iterdir()] == ["50-headroom.conf"]   # temp file replaced, not left


def test_journal_cap_restart_failure_is_not_ok(helper, monkeypatch, tmp_path):
    monkeypatch.setattr(helper, "JOURNALD_DROPIN", str(tmp_path / "d" / "50.conf"))
    helper.run = lambda argv, **k: (1, "", "Failed to restart")
    r = helper.act_journal_cap({"max_mb": 500})
    assert not r["ok"] and "Failed to restart" in r["stderr_tail"]


def test_snap_cache_removes_files_and_sizes_only_unlinked_blocks(helper, monkeypatch, tmp_path):
    cache = tmp_path / "cache"
    solo = write(cache / "solo", b"x" * 60000)
    shared = write(cache / "shared", b"y" * 60000)
    os.link(shared, tmp_path / "elsewhere")             # st_nlink == 2: freeing the name frees nothing
    keep = write(cache / "sub" / "nested", b"z" * 60000)  # depth_limit=1: sub-directories untouched
    monkeypatch.setattr(helper, "SNAP_CACHE", str(cache))
    assert os.stat(shared).st_nlink == 2 and os.stat(solo).st_nlink == 1
    solo_blocks = os.stat(solo).st_blocks * 512
    dry = helper.act_snap_cache({}, dry=True)
    assert dry["freed_bytes"] == solo_blocks and os.path.exists(solo)   # dry run: counted, not deleted
    r = helper.act_snap_cache({})
    assert r["ok"] and r["files"] == 2 and r["freed_bytes"] == solo_blocks
    assert not os.path.exists(solo) and not os.path.exists(shared)
    assert os.path.exists(tmp_path / "elsewhere") and os.path.exists(keep)


def test_crash_var_removes_only_crash_files(helper, monkeypatch, tmp_path):
    crash = tmp_path / "crash"
    gone = ["a.crash", "b.upload", "c.uploaded"]
    kept = ["notes.txt", "sub/d.crash"]
    for n in gone + kept:
        write(crash / n, b"x" * 5000)
    monkeypatch.setattr(helper, "VAR_CRASH", str(crash))
    r = helper.act_crash_var({})
    assert r["ok"] and r["files"] == 3 and r["freed_bytes"] > 0
    assert not any((crash / n).exists() for n in gone)
    assert all((crash / n).exists() for n in kept)


def test_crash_coredump_clears_both_dirs_top_level_only(helper, monkeypatch, tmp_path):
    d1, d2 = tmp_path / "apport", tmp_path / "systemd"
    write(d1 / "core.1", b"x" * 5000)
    write(d2 / "core.2", b"x" * 5000)
    write(d2 / "deep" / "core.3", b"x" * 5000)
    monkeypatch.setattr(helper, "COREDUMP_DIRS", (str(d1), str(d2)))
    r = helper.act_crash_coredump({})
    assert r["ok"] and r["files"] == 2
    assert not (d1 / "core.1").exists() and not (d2 / "core.2").exists()
    assert (d2 / "deep" / "core.3").exists()


def test_tmp_var_uses_var_tmp_and_30_day_default(helper, monkeypatch, tmp_path):
    vt = tmp_path / "vartmp"
    old = write(vt / "old", b"x" * 5000, mtime=_old(40))
    mid = write(vt / "mid", b"x" * 5000, mtime=_old(10))
    new = write(vt / "new", b"x" * 5000)
    monkeypatch.setattr(helper, "VAR_TMP", str(vt))
    monkeypatch.setattr(helper, "TMP", str(tmp_path / "must-not-touch"))
    monkeypatch.setattr(helper, "open_files", lambda: set())
    (plan,) = helper.validate_plan({"actions": [{"id": "tmp.var"}]})
    assert plan == ("tmp.var", {"days": 30})
    r = helper.act_tmp_var(plan[1])
    assert r["id"] == "tmp.var" and r["ok"] and r["files"] == 1
    assert not os.path.exists(old) and os.path.exists(mid) and os.path.exists(new)


def test_tmp_var_days_param_changes_the_cutoff(helper, monkeypatch, tmp_path):
    vt = tmp_path / "vartmp"
    mid = write(vt / "mid", b"x" * 5000, mtime=_old(10))
    monkeypatch.setattr(helper, "VAR_TMP", str(vt))
    monkeypatch.setattr(helper, "open_files", lambda: set())
    assert helper.act_tmp_var({"days": 30})["files"] == 0 and os.path.exists(mid)
    assert helper.act_tmp_var({"days": 7})["files"] == 1 and not os.path.exists(mid)


def test_cache_man_empties_root_but_keeps_it(helper, monkeypatch, tmp_path):
    man = tmp_path / "man"
    write(man / "cat1" / "page", b"x" * 5000)
    write(man / "index.db", b"x" * 5000)
    monkeypatch.setattr(helper, "MAN_CACHE", str(man))
    r = helper.act_cache_man({})
    assert r["id"] == "cache.man" and r["ok"] and r["files"] == 2 and r["freed_bytes"] > 0
    assert man.is_dir() and list(man.iterdir()) == []


def test_cache_fontconfig_clears_then_runs_fc_cache(helper, monkeypatch, tmp_path):
    fc = tmp_path / "fontconfig"
    write(fc / "x.cache-7", b"x" * 5000)
    monkeypatch.setattr(helper, "FONT_CACHE", str(fc))
    monkeypatch.setattr(helper, "have", lambda tool: tool == "fc-cache")
    r = helper.act_cache_fontconfig({})
    assert r["ok"] and list(fc.iterdir()) == []
    assert helper.calls == [["fc-cache", "-s"]]


def test_cache_fontconfig_without_fc_cache_and_dry_run(helper, monkeypatch, tmp_path):
    fc = tmp_path / "fontconfig"
    write(fc / "x.cache-7", b"x" * 5000)
    monkeypatch.setattr(helper, "FONT_CACHE", str(fc))
    monkeypatch.setattr(helper, "have", lambda tool: False)
    assert helper.act_cache_fontconfig({}, dry=True)["freed_bytes"] > 0
    assert (fc / "x.cache-7").exists() and helper.calls == []
    assert helper.act_cache_fontconfig({})["ok"] and helper.calls == []


def test_cache_fontconfig_fc_cache_failure_is_reported(helper, monkeypatch, tmp_path):
    monkeypatch.setattr(helper, "FONT_CACHE", str(tmp_path / "none"))
    monkeypatch.setattr(helper, "have", lambda tool: True)
    helper.run = lambda argv, **k: (1, "", "fc-cache: boom")
    r = helper.act_cache_fontconfig({})
    assert not r["ok"] and "fc-cache -s" in r["stderr_tail"]


def test_flatpak_system_unused_argv_and_freed(helper, monkeypatch, tmp_path):
    fp = tmp_path / "flatpak"
    blob = write(fp / "runtime" / "blob", b"x" * 60000)
    monkeypatch.setattr(helper, "FLATPAK_SYSTEM", str(fp))
    monkeypatch.setattr(helper, "have", lambda tool: tool == "flatpak")
    helper.run = lambda argv, timeout=1800, extra_env=None: (helper.calls.append(argv), os.unlink(blob), (0, "", ""))[2]
    r = helper.act_flatpak_system({})
    assert helper.calls == [["flatpak", "uninstall", "--system", "--unused", "-y", "--noninteractive"]]
    assert r["id"] == "flatpak.system_unused" and r["ok"] and r["freed_bytes"] >= 60000


def test_flatpak_system_unused_missing_tool_is_a_noop(helper, monkeypatch):
    monkeypatch.setattr(helper, "have", lambda tool: False)
    r = helper.act_flatpak_system({})
    assert r["ok"] and r["freed_bytes"] == 0 and "not installed" in r["stderr_tail"]
    assert helper.calls == []
