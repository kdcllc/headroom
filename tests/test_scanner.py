import os
import time

from headroom.domain.models import CleanerDef, Option, Target
from headroom.infrastructure import scanner
from headroom.infrastructure.scanner import ScanContext, collect_target, du, safe_glob, scan_option

from .conftest import write


def _opt(targets, **kw):
    return Option(id="t.opt", label="T", description="", rating="safe", targets=targets, **kw)


def test_du_sparse_file_uses_blocks(tmp_path):
    p = tmp_path / "sparse"
    with open(p, "wb") as fh:
        fh.truncate(100 * 1024 * 1024)
    u = du(str(p))
    assert u.apparent == 100 * 1024 * 1024
    assert u.disk < 1024 * 1024


def test_du_hard_links_counted_once(tmp_path):
    write(tmp_path / "d" / "a", b"x" * 100000)
    os.link(tmp_path / "d" / "a", tmp_path / "d" / "b")
    single = du(str(tmp_path / "d" / "a")).disk
    u = du(str(tmp_path / "d"))
    assert u.count == 1
    assert u.disk == single + os.lstat(tmp_path / "d").st_blocks * 512


def test_du_does_not_follow_symlinks(tmp_path):
    write(tmp_path / "big" / "f", b"x" * 1_000_000)
    (tmp_path / "d").mkdir()
    os.symlink(tmp_path / "big", tmp_path / "d" / "link")
    u = du(str(tmp_path / "d"))
    assert u.disk < 100_000


def test_du_cross_device_skipped(tmp_path, monkeypatch):
    write(tmp_path / "d" / "same" / "f", b"x" * 50000)
    write(tmp_path / "d" / "mnt" / "f", b"x" * 500000)
    real_scandir = os.scandir

    class FakeEntry:
        def __init__(self, e):
            self._e = e
            self.path = e.path
            self.name = e.name

        def stat(self, follow_symlinks=False):
            st = self._e.stat(follow_symlinks=False)
            if self.name == "mnt":
                vals = list(st)
                vals[2] = st.st_dev + 1  # st_dev
                return os.stat_result(vals)
            return st

    class FakeIt:
        def __init__(self, p):
            self._it = real_scandir(p)

        def __enter__(self):
            return self

        def __iter__(self):
            return (FakeEntry(e) for e in self._it)

        def __exit__(self, *a):
            self._it.close()

    monkeypatch.setattr(scanner.os, "scandir", lambda p: FakeIt(p))
    u = du(str(tmp_path / "d"))
    assert u.disk < 400000


def test_safe_glob_does_not_follow_wildcard_symlinks(home, policy, tmp_path):
    write(home / ".cache/mozilla/firefox/real.default/cache2/x")
    outside = tmp_path / "outside" / "cache2"
    write(outside / "precious")
    os.symlink(tmp_path / "outside", home / ".cache/mozilla/firefox/evil")
    got = safe_glob(str(home / ".cache/mozilla/firefox/*/cache2"), policy)
    assert got == [str(home / ".cache/mozilla/firefox/real.default/cache2")]


def test_safe_glob_literal_current_symlink_inside_root(home, policy):
    write(home / "snap/slack/42/.config/Slack/Cache/f")
    os.symlink("42", home / "snap/slack/current")
    got = safe_glob(str(home / "snap/slack/current/.config/Slack/Cache"), policy)
    assert got == [str(home / "snap/slack/42/.config/Slack/Cache")]


def test_safe_glob_doublestar(home):
    write(home / ".cache/a/b/c/x.log")
    write(home / ".cache/x.log")
    got = sorted(safe_glob(str(home / ".cache/**/*.log")))
    assert got == [str(home / ".cache/a/b/c/x.log"), str(home / ".cache/x.log")]


def test_contents_target_symlink_root_refused(home, policy, tmp_path):
    """A cache root that is itself a symlink outside the allow-list is refused."""
    docs = home / "Documents"
    write(docs / "thesis.odt")
    (home / ".cache").mkdir()
    os.symlink(docs, home / ".cache" / "evilapp")
    ctx = ScanContext(policy=policy)
    entries = collect_target(Target("contents", str(home / ".cache/evilapp")), _opt([]), ctx)
    assert entries == []


def test_contents_entries_and_symlink_child(home, policy):
    write(home / ".cache/app/a", b"x" * 5000)
    write(home / "Documents/keep.txt")
    os.symlink(home / "Documents", home / ".cache/app/docs-link")
    ctx = ScanContext(policy=policy)
    entries = collect_target(Target("contents", str(home / ".cache/app")), _opt([]), ctx)
    kinds = {os.path.basename(e.path): e.kind for e in entries}
    assert kinds == {"a": "file", "docs-link": "link"}


def test_keep_newest_n(home, policy):
    base = home / ".config/Cursor/CachedData"
    now = time.time()
    for i, name in enumerate(["old", "mid", "new"]):
        write(base / name / "f", mtime=now - (3 - i) * 86400)
        os.utime(base / name, (now - (3 - i) * 86400,) * 2)
    policy.register_app_root(str(home / ".config/Cursor"))
    ctx = ScanContext(policy=policy)
    entries = collect_target(Target("contents", str(base), keep_newest_n=1), _opt([]), ctx)
    assert sorted(os.path.basename(e.path) for e in entries) == ["mid", "old"]


def test_min_age(home, policy):
    base = home / ".cache/hist"
    now = time.time()
    write(base / "old" / "f", mtime=now - 200 * 86400)
    os.utime(base / "old", (now - 200 * 86400,) * 2)
    write(base / "new" / "f")
    ctx = ScanContext(policy=policy, config={"history_days": 90})
    entries = collect_target(Target("contents", str(base), min_age_days="$history_days"), _opt([]), ctx)
    assert [os.path.basename(e.path) for e in entries] == ["old"]


def test_exclude_patterns(home, policy):
    write(home / ".cache/a/keep.lock")
    write(home / ".cache/a/drop")
    ctx = ScanContext(policy=policy)
    entries = collect_target(Target("contents", str(home / ".cache/a"), exclude=["*.lock"]), _opt([]), ctx)
    assert [os.path.basename(e.path) for e in entries] == ["drop"]


def test_sockets_never_entries(home, policy):
    import socket
    (home / ".cache/s").mkdir(parents=True)
    sock_path = str(home / ".cache/s/sock")
    s = socket.socket(socket.AF_UNIX)
    try:
        s.bind(sock_path)
        ctx = ScanContext(policy=policy)
        entries = collect_target(Target("contents", str(home / ".cache/s")), _opt([]), ctx)
        assert entries == []
    finally:
        s.close()


def test_split_and_scan_option(home, policy):
    write(home / ".cache/one/f", b"x" * 9000)
    write(home / ".cache/two/f", b"x" * 9000)
    opt = _opt([Target("contents", str(home / ".cache"))], split=True)
    c = CleanerDef(id="t", label="T", category="User Caches", options=[opt])
    rows = scan_option(opt, c, ScanContext(policy=policy))
    assert sorted(r.key for r in rows) == ["t.opt:one", "t.opt:two"]
    assert all(r.size > 0 for r in rows)


def test_full_scan_on_fake_home(home):
    from headroom.infrastructure.registry import default_data_dir, load_registry
    write(home / ".config/Cursor/Cache/Cache_Data/data_1", b"x" * 20000)
    write(home / ".config/Cursor/User/globalStorage/state.vscdb", b"x" * 20000)
    write(home / ".cache/thumbnails/normal/a.png", b"x" * 20000)
    reg = load_registry(default_data_dir(), custom_dir="", discover=True, strict=True)
    ctx = ScanContext(policy=reg.policy, run_probes=False)
    results = scanner.scan(reg, ctx)
    keys = {r.key for rs in results.values() for r in rs}
    assert "cursor.cache" in keys
    assert "thumbnails.cache" in keys
    info = [r for r in results["cursor"] if r.key == "cursor.global_storage_info"][0]
    assert info.option.report_only and not info.selectable and info.size > 0
    # the live state DB is never an entry anywhere
    for rs in results.values():
        for r in rs:
            for e in r.entries:
                assert not e.path.endswith("state.vscdb")


# ------------------------------------------------------- row grouping contract
def _split_opt(oid, targets, group_by=None, **kw):
    extra = {"group_by": group_by} if group_by else {}
    return Option(id=oid, label="T", description="", rating="safe", targets=targets,
                  split=True, **extra, **kw)


def _rows(opt, policy, **ctx_kw):
    c = CleanerDef(id="t", label="T", category="User Caches", options=[opt])
    return scan_option(opt, c, ScanContext(policy=policy, **ctx_kw))


def _flatpak(home):
    for app in ("org.a.App", "org.b.App"):
        write(home / ".var/app" / app / "cache/fontconfig/f", b"x" * (9000 if app == "org.a.App" else 20000))
    write(home / ".var/app/org.b.App/cache/other", b"x" * 5000)


def test_flatpak_shipped_option_one_row_per_app(home):
    from headroom.infrastructure.registry import default_data_dir, load_registry
    _flatpak(home)
    reg = load_registry(default_data_dir(), custom_dir="", discover=False, strict=True)
    opt = reg.option("flatpak-app-caches.cache")
    assert opt.targets[0].mode == "contents" and opt.group_by == "base"
    rows = scan_option(opt, reg.cleaner("flatpak-app-caches"), ScanContext(policy=reg.policy))
    by_key = {r.key: r for r in rows}
    assert sorted(by_key) == ["flatpak-app-caches.cache:org.a.App", "flatpak-app-caches.cache:org.b.App"]
    assert by_key["flatpak-app-caches.cache:org.a.App"].label == "org.a.App"
    for app, r in (("org.a.App", by_key["flatpak-app-caches.cache:org.a.App"]),
                   ("org.b.App", by_key["flatpak-app-caches.cache:org.b.App"])):
        cache = str(home / ".var/app" / app / "cache")
        assert all(os.path.dirname(e.path) == cache for e in r.entries)   # never the cache dir itself
        assert r.size == sum(e.size for e in r.entries) > 0
    assert len(by_key["flatpak-app-caches.cache:org.b.App"].entries) == 2
    assert len({r.key for r in rows}) == len(rows)


def test_group_by_base_dir_mode_does_not_collapse(home, policy):
    """The old shipped shape (dir mode) used to return `...:cache` twice."""
    _flatpak(home)
    opt = _split_opt("t.opt", [Target("dir", str(home / ".var/app/*/cache"))], "base")
    rows = _rows(opt, policy)
    assert sorted(r.key for r in rows) == ["t.opt:org.a.App", "t.opt:org.b.App"]


def test_group_by_entry_collision_is_disambiguated(home, policy):
    _flatpak(home)
    opt = _split_opt("t.opt", [Target("contents", str(home / ".var/app/*/cache"))])
    rows = _rows(opt, policy)
    fc = [r for r in rows if r.key.startswith("t.opt:fontconfig")]
    assert sorted(r.key for r in fc) == ["t.opt:fontconfig@org.a.App", "t.opt:fontconfig@org.b.App"]
    assert {r.key: r.size for r in fc}["t.opt:fontconfig@org.a.App"] < \
        {r.key: r.size for r in fc}["t.opt:fontconfig@org.b.App"]
    keys = [r.key for r in rows]
    assert len(keys) == len(set(keys)) == 3
    assert len({r.key: r for r in rows}) == len(rows)   # the window.py keying loses nothing
    assert [r.key for r in _rows(opt, policy)] == keys  # deterministic


def test_collision_falls_back_to_counter(home, policy):
    write(home / ".cache/x/same/f", b"x" * 9000)
    write(home / ".cache/y/same/f", b"x" * 9000)
    write(home / ".cache/z/same/f", b"x" * 9000)
    opt = _split_opt("t.opt", [Target("contents", str(home / ".cache/x")),
                               Target("contents", str(home / ".cache/y")),
                               Target("contents", str(home / ".cache/z"))])
    keys = sorted(r.key for r in _rows(opt, policy))
    assert keys == ["t.opt:same@x", "t.opt:same@y", "t.opt:same@z"]
    # identical ancestor names at every depth: counter in path order
    from headroom.domain.models import Entry
    e1 = Entry(path="/a/n/same", root="/a", size=1)
    e2 = Entry(path="/b/n/same", root="/b", size=1)
    rows = scanner._disambiguate([("same", "same", [e1]), ("same", "same", [e2])])
    assert [k for k, _ in rows] == ["same@a", "same@b"]
    e3 = Entry(path="/n/same", root="/", size=1)
    e4 = Entry(path="/n/same", root="/", size=1)
    rows = scanner._disambiguate([("same", "same", [e3]), ("same", "same", [e4])])
    keys = [k for k, _ in rows]
    assert len(set(keys)) == 2 and keys[0] != keys[1]


def test_group_by_label_groups_selector_labels(home, policy):
    write(home / ".cache/app/a1/f", b"x" * 9000)
    write(home / ".cache/app/a2/f", b"x" * 9000)
    write(home / ".cache/app/b1/f", b"x" * 9000)
    from headroom.infrastructure import selectors
    selectors.SELECTORS["_t_label"] = lambda ps, a, env: [
        (p, "grp-a" if os.path.basename(p).startswith("a") else "grp-b") for p in ps]
    try:
        t = Target("contents", str(home / ".cache/app"), selector="_t_label")
        rows = _rows(_split_opt("t.opt", [t], "label"), policy)
    finally:
        del selectors.SELECTORS["_t_label"]
    by = {r.key: r for r in rows}
    assert sorted(by) == ["t.opt:grp-a", "t.opt:grp-b"]
    assert len(by["t.opt:grp-a"].entries) == 2 and by["t.opt:grp-a"].label == "grp-a"


def test_nested_entries_are_not_double_counted(home, policy):
    write(home / ".cache/app/outer/f", b"x" * 9000)
    write(home / ".cache/app/outer/inner/g", b"x" * 9000)
    opt = _split_opt("t.opt", [Target("contents", str(home / ".cache/app")),
                               Target("contents", str(home / ".cache/app/outer"))])
    rows = _rows(opt, policy)
    entry_paths = [e.path for r in rows for e in r.entries]
    for p in entry_paths:
        assert not any(q != p and q.startswith(p + "/") for q in entry_paths)
    assert str(home / ".cache/app/outer") not in entry_paths
    assert str(home / ".cache/app/outer/inner") in entry_paths
    total = sum(r.size for r in rows)
    assert total == sum(e.size for r in rows for e in r.entries)
    assert len(entry_paths) == len(set(entry_paths))


def test_keep_newest_per_glob_target(home, policy):
    now = time.time()
    apps = home / "Applications"
    for i, name in enumerate(("Cursor-1", "Cursor-2", "Cursor-3")):
        write(apps / f"{name}.AppImage", mtime=now - (3 - i) * 86400)
    dl = home / "Downloads"
    write(dl / "Cursor-9.AppImage", mtime=now - 5 * 86400)
    write(dl / "Cursor-10.AppImage", mtime=now - 1 * 86400)
    write(home / "Applications/Cursor-x.AppImage.bak")
    opt = _opt([Target("glob", str(apps / "Cursor*.AppImage"), keep_newest_n=1),
                Target("glob", str(dl / "Cursor*.AppImage"), keep_newest_n=1)])
    entries = []
    for t in opt.targets:
        entries += collect_target(t, opt, ScanContext(policy=policy))
    got = sorted(os.path.relpath(e.path, home) for e in entries)
    assert got == ["Applications/Cursor-1.AppImage", "Applications/Cursor-2.AppImage",
                   "Downloads/Cursor-9.AppImage"]
    only = collect_target(opt.targets[0], opt, ScanContext(policy=policy))
    assert sorted(os.path.basename(e.path) for e in only) == ["Cursor-1.AppImage", "Cursor-2.AppImage"]


def test_root_size_applies_to_root_fallback(home, policy, monkeypatch):
    from headroom.domain.models import total_size
    from headroom.infrastructure import commands
    mk = lambda oid, **kw: Option(  # noqa: E731
        id=oid, label="B", description="", rating="safe", method="command",
        command="docker.builder", command_only=True, probe="docker_df:Build Cache",
        root_fallback={"id": "docker.builder"}, overlap="bc", **kw)
    opt, opt_all = mk("d.b"), mk("d.ball")
    c = CleanerDef(id="d", label="D", category="Docker", options=[opt, opt_all])
    monkeypatch.setattr(commands, "resolve", lambda _c: None)
    sizes = {"docker.builder": 4096}
    # user probe unavailable (not in the docker group): helper size is shown
    monkeypatch.setattr(commands, "probe", lambda *_a: commands.Probe(None, detail="denied"))
    ctx = ScanContext(policy=policy, helper_available=True, root_sizes=sizes)
    (r,) = scan_option(opt, c, ctx)
    assert r.size == 4096 and r.size_known and r.root_actions
    (r2,) = scan_option(opt_all, c, ctx)
    assert total_size([r, r2]) == 4096          # shared root id: overlap counts it once
    # probes off: same
    (r,) = scan_option(opt, c, ScanContext(policy=policy, helper_available=True, run_probes=False,
                                            root_sizes=sizes))
    assert r.size == 4096
    # a size the user can read wins over the root-measured one
    monkeypatch.setattr(commands, "probe", lambda *_a: commands.Probe(777))
    (r,) = scan_option(opt, c, ctx)
    assert r.size == 777
    # nothing measured: unknown
    monkeypatch.setattr(commands, "probe", lambda *_a: commands.Probe(None))
    (r,) = scan_option(opt, c, ScanContext(policy=policy, helper_available=True))
    assert not r.size_known


# ------------------------------------------------ per-row running spec (G-25)
def _fake_proc(root, pid, comm):
    d = root / str(pid)
    d.mkdir(parents=True)
    (d / "comm").write_text(comm + "\n")
    (d / "cmdline").write_text(comm + "\0")


def _child_rows(home, policy, names=("foo-app", "Slack")):
    from headroom.infrastructure.registry import default_data_dir, load_registry
    for n in names:
        write(home / ".cache" / n / "f", b"x" * 9000)
    reg = load_registry(default_data_dir(), custom_dir="", discover=False, strict=True)
    opt = reg.option("other-caches.child")
    ctx = ScanContext(policy=reg.policy, run_probes=False, known_dirs=reg.known_static_dirs())
    return reg, scan_option(opt, reg.cleaner(opt.cleaner_id), ctx)


def test_cache_child_rows_carry_their_own_running_spec(home, policy):
    _reg, rows = _child_rows(home, policy)
    by_key = {r.key: r for r in rows}
    assert set(by_key) == {"other-caches.child:foo-app", "other-caches.child:Slack"}
    assert by_key["other-caches.child:foo-app"].running.process_names == ["foo-app"]
    assert by_key["other-caches.child:Slack"].running.process_names == ["Slack", "slack"]
    assert all(r.requires_app_closed for r in rows)
    assert not any(r.option.requires_app_closed for r in rows)   # it is the row, not the option
    assert not any(r.running_now for r in rows)                  # nothing scanned for processes yet


def test_other_split_rows_have_no_row_spec(home, policy):
    write(home / ".cache/one/f", b"x" * 9000)
    opt = _opt([Target("contents", str(home / ".cache"))], split=True)
    c = CleanerDef(id="t", label="T", category="User Caches", options=[opt])
    rows = scan_option(opt, c, ScanContext(policy=policy))
    assert rows and all(r.running is None and not r.requires_app_closed for r in rows)


def test_scan_flags_only_the_running_rows_app(home, tmp_path):
    reg, _rows = _child_rows(home, None)
    proc = tmp_path / "proc"
    _fake_proc(proc, 4242, "slack")
    seen = {}
    ctx = ScanContext(policy=reg.policy, run_probes=False)
    out = scanner.scan(reg, ctx, proc_root=str(proc), max_workers=1,
                       on_cleaner=lambda c, results, running: seen.setdefault(c.id, running))
    rows = {r.key: r for r in out["other-caches"]}
    assert rows["other-caches.child:Slack"].running_now is True
    assert rows["other-caches.child:foo-app"].running_now is False
    assert seen["other-caches"] is False          # the cleaner itself has no running spec


def test_planner_skip_keys_on_the_row(home, policy):
    from headroom.domain import planner
    _reg, rows = _child_rows(home, policy)
    slack = "other-caches.child:Slack"
    plan = planner.build_plan(rows, dry_run=True, skip_cleaners={slack})
    assert [i.result.key for i in plan.items] == ["other-caches.child:foo-app"]
    assert len(planner.build_plan(rows, dry_run=True, skip_cleaners={"other-caches"}).items) == 0
    assert len(planner.build_plan(rows, dry_run=True).items) == 2


def test_overlap_totals_add_rows_of_one_option_and_take_max_across_options(home, policy):
    from headroom.domain.models import ScanResult, total_size
    c = CleanerDef(id="hf", label="HF", category="Developer Caches", options=[])
    models = Option(id="hf.models", label="m", description="", rating="caution", overlap="hf-hub")
    prune = Option(id="hf.prune", label="p", description="", rating="caution", overlap="hf-hub")
    rows = [ScanResult(key=f"m{i}", option=models, cleaner=c, label="m", size=s)
            for i, s in enumerate((100, 200, 300))]
    assert total_size(rows) == 600
    assert total_size([*rows, ScanResult(key="p", option=prune, cleaner=c, label="p", size=900)]) == 900
    assert total_size([*rows, ScanResult(key="p", option=prune, cleaner=c, label="p", size=50)]) == 600


def test_shipped_docker_builder_options_share_one_build_cache_total(home, policy, monkeypatch):
    from headroom.domain.models import total_size
    from headroom.infrastructure import commands
    from headroom.infrastructure.registry import default_data_dir, load_registry
    reg = load_registry(default_data_dir(), custom_dir="", discover=False, strict=True)
    monkeypatch.setattr(commands, "resolve", lambda _c: None)
    monkeypatch.setattr(commands, "probe", lambda *_a: commands.Probe(None))
    ctx = ScanContext(policy=policy, helper_available=True, root_sizes={"docker.builder": 8192})
    docker = reg.cleaner("docker")
    rows = [scan_option(reg.option(oid), docker, ctx)[0]
            for oid in ("docker.builder", "docker.builder_all", "docker.builder_old")]
    assert [r.size for r in rows] == [8192] * 3
    assert rows[2].root_actions == [{"id": "docker.builder", "until_hours": 168}]
    assert total_size(rows) == 8192


def _info_option(oid):
    return Option(id=oid, label="I", description="", rating="advanced", root=True,
                  method="report", report_only=True,
                  probe_paths=["/nonexistent-headroom-probe"])


def test_root_values_become_option_detail(home, policy):
    c = CleanerDef(id="s", label="S", category="System", options=[])
    ctx = ScanContext(policy=policy, root_values={
        "snap.retain": 3,
        "timeshift.info": {"snapshots": 2, "device": "sda1 (sda)", "free_bytes": 35200000000}})
    (r,) = scan_option(_info_option("snap.retain"), c, ctx)
    assert r.detail == "Currently keeping 3 revisions"
    (r,) = scan_option(_info_option("timeshift.info"), c, ctx)
    assert r.detail == "2 snapshots on sda1 (sda), 35.2 GB free"


def test_root_values_absent_or_malformed_give_no_detail(home, policy):
    c = CleanerDef(id="s", label="S", category="System", options=[])
    for values in ({}, {"snap.retain": "3"}, {"snap.retain": True},
                   {"timeshift.info": {"snapshots": "2"}}, {"timeshift.info": 7}):
        oid = "snap.retain" if "snap.retain" in values else "timeshift.info"
        rows = scan_option(_info_option(oid), c, ScanContext(policy=policy, root_values=values))
        assert all(r.detail is None for r in rows)
