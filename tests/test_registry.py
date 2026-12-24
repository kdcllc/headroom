import json
import os

import pytest

from headroom.infrastructure import registry
from headroom.infrastructure.registry import RegistryError, load_registry

from .conftest import write

DATA = registry.default_data_dir()


def _write_def(d, name, obj):
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name), "w") as fh:
        fh.write(obj if isinstance(obj, str) else json.dumps(obj))


def _minimal(**over):
    opt = {
        "id": "x.cache",
        "label": "X",
        "description": "",
        "rating": "safe",
        "targets": [{"mode": "contents", "path": "~/.cache/x"}],
    }
    opt.update(over.pop("option", {}))
    d = {"id": "x", "label": "X", "category": "User Caches", "options": [opt]}
    d.update(over)
    return d


def test_builtin_registry_loads_strict(home):
    reg = load_registry(DATA, custom_dir="", strict=True, discover=False)
    assert not reg.errors
    ids = [o.id for o in reg.options()]
    assert len(ids) == len(set(ids))
    # spot-check §4 coverage
    for oid in (
        "cursor.cached_data",
        "cursor.workspace_stale",
        "vscode.cache",
        "vscode-insiders.old_extensions",
        "firefox.cache",
        "chrome.cache",
        "apt.clean",
        "journal.vacuum",
        "snap.disabled",
        "docker.volumes",
        "trash.home",
        "go.modcache",
        "huggingface.models",
        "cursor.global_storage_backup",
    ):
        assert oid in ids, oid
    cats = {c.category for c in reg.cleaners}
    assert cats <= set(registry.CATEGORIES)


def test_template_expands_list_vars(home):
    reg = load_registry(DATA, custom_dir="", strict=True, discover=False)
    cache = reg.option("vscode.cache")
    roots = {t.path.split("/Cache")[0] for t in cache.targets if t.path.endswith("/Cache")}
    assert str(home / ".config/Code") in roots
    assert str(home / "snap/code/current/.config/Code") in roots
    assert str(home / ".var/app/com.visualstudio.code/config/Code") in roots
    # VSCodium has no remote server -> server options dropped
    assert reg.option("vscodium.server_bin") is None


def test_never_targets_state_vscdb(home):
    reg = load_registry(DATA, custom_dir="", strict=True, discover=False)
    for o in reg.options():
        for t in o.targets:
            assert not t.path.endswith("state.vscdb"), o.id
            assert "settings.json" not in t.path


def test_bad_json(home, tmp_path):
    d = tmp_path / "defs"
    _write_def(d, "bad.json", "{ not json")
    reg = load_registry(str(d), custom_dir="", discover=False)
    assert reg.errors and "bad.json" in reg.errors[0]
    with pytest.raises(RegistryError):
        load_registry(str(d), custom_dir="", discover=False, strict=True)


@pytest.mark.parametrize(
    "over,msg",
    [
        ({"option": {"rating": "yolo"}}, "unknown rating"),
        ({"option": {"method": "shred"}}, "unknown method"),
        ({"option": {"targets": [{"mode": "nuke", "path": "~/.cache/x"}]}}, "unknown mode"),
        ({"option": {"targets": [{"mode": "contents", "path": "~/projects"}]}}, "outside the allow-list"),
        ({"option": {"targets": [{"mode": "contents", "path": "~/.ssh"}]}}, "deny-list"),
        ({"option": {"targets": [{"mode": "contents", "path": "/etc"}]}}, "deny-list"),
        ({"option": {"targets": [{"mode": "contents", "path": "~/.cache/../.ssh"}]}}, "'..'"),
        ({"option": {"targets": [{"mode": "glob", "path": "~/.local/share/**/x"}]}}, r"'\*\*'"),
        ({"option": {"command": "rm -rf /"}}, "allow-list"),
        (
            {"option": {"root": True, "method": "root_action", "root_action": {"id": "shell"}, "targets": []}},
            "unknown root action",
        ),
        ({"option": {"targets": [{"mode": "contents", "path": "~/.cache/x", "selector": "evil"}]}}, "unknown selector"),
        ({"category": "Nope"}, "unknown category"),
        ({"id": "Bad Id!"}, "bad cleaner id"),
    ],
)
def test_validation_rejects(home, tmp_path, over, msg):
    d = tmp_path / "defs"
    _write_def(d, "x.json", _minimal(**over))
    with pytest.raises(RegistryError, match=msg):
        load_registry(str(d), custom_dir="", discover=False, strict=True)


def test_config_app_root_registered(home, tmp_path):
    d = tmp_path / "defs"
    _write_def(d, "x.json", _minimal(option={"targets": [{"mode": "contents", "path": "~/.config/FooApp/Cache"}]}))
    reg = load_registry(str(d), custom_dir="", discover=False, strict=True)
    assert str(home / ".config/FooApp") in reg.policy.app_roots
    assert not reg.policy.check(str(home / ".config/OtherApp/Cache/x"))


def test_custom_definitions_restricted(home, tmp_path):
    builtin = tmp_path / "defs"
    _write_def(builtin, "x.json", _minimal())
    custom = tmp_path / "custom"
    ok = _minimal(
        id="mine",
        option={"id": "mine.junk", "rating": "caution", "targets": [{"mode": "contents", "path": "~/myapp/cache"}]},
    )
    _write_def(custom, "ok.json", ok)
    safe = _minimal(
        id="mine2",
        option={"id": "mine2.junk", "rating": "safe", "targets": [{"mode": "contents", "path": "~/other/cache"}]},
    )
    _write_def(custom, "safe.json", safe)
    outside = _minimal(
        id="mine3",
        option={"id": "mine3.junk", "rating": "caution", "targets": [{"mode": "contents", "path": "/opt/x"}]},
    )
    _write_def(custom, "outside.json", outside)
    cmd = _minimal(id="mine4", option={"id": "mine4.junk", "rating": "caution", "command": "npm.clean"})
    _write_def(custom, "cmd.json", cmd)
    reg = load_registry(str(builtin), custom_dir=str(custom), discover=False)
    assert reg.cleaner("mine") is not None and reg.cleaner("mine").custom
    assert reg.cleaner("mine2") is None and reg.cleaner("mine3") is None and reg.cleaner("mine4") is None
    assert len(reg.errors) == 3
    assert any("caution or advanced" in e for e in reg.errors)
    assert any("under $HOME" in e for e in reg.errors)


def test_duplicate_option_ids(home, tmp_path):
    d = tmp_path / "defs"
    _write_def(d, "a.json", _minimal())
    _write_def(d, "b.json", _minimal(id="y"))
    reg = load_registry(str(d), custom_dir="", discover=False)
    assert any("duplicate option id" in e for e in reg.errors)


def test_electron_autodiscovery(home):
    for sub in ("Cache", "GPUCache", "Local Storage"):
        (home / ".config" / "WeirdApp" / sub).mkdir(parents=True)
    write(home / ".config" / "WeirdApp" / "Cache" / "data_0")
    (home / ".config" / "NotElectron" / "Cache").mkdir(parents=True)
    for sub in ("Cache", "Code Cache"):  # already covered by the Slack definition
        (home / ".config" / "Slack" / sub).mkdir(parents=True)
    reg = load_registry(DATA, custom_dir="", discover=True, strict=True)
    auto = [c for c in reg.cleaners if c.source == "auto-discovery"]
    assert [c.id for c in auto] == ["electron-weirdapp"]
    opts = {o.id for o in auto[0].options}
    assert opts == {"electron-weirdapp.cache", "electron-weirdapp.logs"}
    # never Local Storage
    assert not any("Local Storage" in t.path for o in auto[0].options for t in o.targets)


def test_root_actions_match_helper():
    import importlib.machinery
    import importlib.util

    path = os.path.join(os.path.dirname(DATA), "..", "helper", "headroom-helper")
    loader = importlib.machinery.SourceFileLoader("helper_mod", os.path.abspath(path))
    spec = importlib.util.spec_from_loader("helper_mod", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    assert set(mod.ACTIONS) == registry.ROOT_ACTIONS


def test_editor_and_electron_options_require_app_closed(home):
    reg = load_registry(DATA, custom_dir="", strict=True, discover=False)
    checked = 0
    for c in reg.cleaners:
        if c.category not in ("Code Editors", "Electron Apps"):
            continue
        for o in c.options:
            checked += 1
            assert o.requires_app_closed, o.id
    assert checked
    for oid in (
        "vscode.server_bin",
        "vscode.server_logs",
        "vscode.server_extensions",
        "cursor.appimages",
        "vscode.snap_revisions",
        "vscode.global_storage_info",
    ):
        assert reg.option(oid).requires_app_closed, oid


def _opt_raw(**kw):
    raw = {
        "id": "g.opt",
        "label": "G",
        "description": "",
        "rating": "caution",
        "split": True,
        "targets": [{"mode": "contents", "path": "~/.cache/g"}],
    }
    raw.update(kw)
    return raw


def _parse_group(raw):
    from headroom.domain.paths import SafetyPolicy

    reg = registry.Registry(policy=SafetyPolicy())
    return registry._parse_option(raw, "g", {}, reg.policy, False, reg)


@pytest.mark.parametrize("value", ["entry", "base", "label"])
def test_group_by_valid_values_load(home, value):
    assert _parse_group(_opt_raw(group_by=value)).group_by == value


def test_group_by_defaults_to_entry(home):
    assert _parse_group(_opt_raw()).group_by == "entry"


def test_group_by_invalid_value_rejected(home):
    with pytest.raises(registry.RegistryError, match="g.opt.*group_by"):
        _parse_group(_opt_raw(group_by="parent"))


def test_group_by_without_split_rejected(home):
    with pytest.raises(registry.RegistryError, match="g.opt.*group_by"):
        _parse_group(_opt_raw(split=False, group_by="base"))


def test_shipped_group_by_options_load_strict(home):
    reg = load_registry(DATA, custom_dir="", strict=True, discover=False)
    assert not reg.errors
    assert reg.option("flatpak-app-caches.cache").group_by == "base"
    assert reg.option("maven.repository").group_by == "label"


# ------------------------------------------------- tool-derived paths (G-17)
def _strict(**kw):
    return load_registry(DATA, custom_dir="", strict=True, discover=False, **kw)


def _skipped_ids(reg):
    return {s.split(":", 1)[0] for s in reg.skipped}


@pytest.mark.parametrize(
    "env,value,gone",
    [
        ("GOCACHE", "/mnt/gc", {"go.build"}),
        ("GOMODCACHE", "/mnt/gm", {"go.modcache"}),
        ("HF_HOME", "/mnt/hf", {"huggingface.models", "huggingface.prune", "huggingface.xet"}),
        ("HF_HUB_CACHE", "/mnt/hfhub", {"huggingface.models", "huggingface.prune"}),
    ],
)
def test_env_path_outside_allow_list_is_skipped_not_fatal(home, monkeypatch, env, value, gone):
    monkeypatch.setenv(env, value)
    reg = _strict()
    assert reg.errors == []
    assert _skipped_ids(reg) == gone
    for oid in gone:
        assert reg.option(oid) is None, oid
    for oid in ("cargo.registry", "torch.kernels", "android.cache", "pip.cache"):
        assert reg.option(oid) is not None, oid
    assert all("outside the allow-list" in s for s in reg.skipped)


def test_env_path_inside_allow_list_still_loads(home, monkeypatch):
    monkeypatch.setenv("GOCACHE", str(home / ".cache/go-elsewhere"))
    reg = _strict()
    assert reg.skipped == []
    assert reg.option("go.build").targets[0].path == str(home / ".cache/go-elsewhere")


def test_tool_resolver_outside_allow_list_is_skipped(home):
    reg = _strict(
        resolve_tools=True, tool_resolver=lambda kind: "/mnt/x" if kind in ("gocache", "yarn_cache") else None
    )
    assert reg.errors == []
    assert _skipped_ids(reg) == {"go.build", "yarn.classic"}
    assert reg.option("go.build") is None and reg.option("yarn.classic") is None
    assert reg.option("cargo.registry") is not None and reg.option("go.modcache") is not None


def test_tool_resolver_inside_allow_list_wins_over_env(home, monkeypatch):
    monkeypatch.setenv("GOCACHE", "/mnt/gc")
    answers = {"gocache": str(home / ".cache/from-tool"), "yarn_cache": str(home / ".cache/yarn2")}
    reg = _strict(resolve_tools=True, tool_resolver=answers.get)
    assert reg.skipped == []
    assert reg.option("go.build").targets[0].path == answers["gocache"]
    assert reg.option("yarn.classic").targets[0].path == answers["yarn_cache"]
    # nothing from the tool for gomodcache: the built-in default applies
    assert reg.option("go.modcache").targets[0].path == str(home / "go/pkg/mod")


def test_failed_tool_falls_back_to_env_then_default(home, monkeypatch):
    monkeypatch.setenv("GOCACHE", str(home / ".cache/env-gc"))
    reg = _strict(resolve_tools=True, tool_resolver=lambda kind: None)
    assert reg.option("go.build").targets[0].path == str(home / ".cache/env-gc")
    assert reg.option("yarn.classic").targets[0].path == str(home / ".cache/yarn")


def test_default_load_never_resolves_tools(home, monkeypatch):
    from headroom.infrastructure import commands

    def boom(kind):
        raise AssertionError(f"tool probe for {kind}")

    monkeypatch.setattr(commands, "tool_cache_dir", boom)
    reg = _strict()  # default: resolve_tools=False
    assert reg.option("go.build") is not None
    reg = _strict(tool_resolver=boom)  # a resolver alone does not switch it on
    assert reg.option("go.build").targets[0].path == str(home / ".cache/go-build")
    assert registry.builtin_vars()["gocache"] == [str(home / ".cache/go-build")]


def test_resolve_tools_uses_commands_module_attribute(home, monkeypatch):
    from headroom.infrastructure import commands

    calls = []
    monkeypatch.setattr(commands, "tool_cache_dir", lambda kind: calls.append(kind))
    _strict(resolve_tools=True)
    assert sorted(calls) == ["gocache", "gomodcache", "yarn_cache"]  # once each


def test_tools_resolved_once_and_only_when_used(home, tmp_path):
    d = tmp_path / "defs"
    _write_def(d, "x.json", _minimal(option={"targets": [{"mode": "contents", "path": "{gocache}"}]}))
    calls = []
    reg = load_registry(
        str(d),
        custom_dir="",
        discover=False,
        strict=True,
        resolve_tools=True,
        tool_resolver=lambda kind: calls.append(kind),
    )
    assert calls == ["gocache"]
    assert reg.option("x.cache").targets[0].path == str(home / ".cache/go-build")


def test_tool_resolved_once_across_cleaners(home, tmp_path):
    d = tmp_path / "defs"
    for cid in ("x", "y"):
        opt = {"id": f"{cid}.cache", "targets": [{"mode": "contents", "path": "{gocache}"}]}
        _write_def(d, f"{cid}.json", _minimal(option=opt, id=cid))
    calls = []
    reg = load_registry(
        str(d),
        custom_dir="",
        discover=False,
        strict=True,
        resolve_tools=True,
        tool_resolver=lambda kind: calls.append(kind),
    )
    assert reg.option("x.cache") is not None and reg.option("y.cache") is not None
    assert calls == ["gocache"]


def test_literal_paths_and_custom_cleaners_still_raise(home, tmp_path, monkeypatch):
    d = tmp_path / "defs"
    _write_def(
        d,
        "x.json",
        _minimal(
            option={"targets": [{"mode": "contents", "path": "{gocache}"}, {"mode": "contents", "path": "~/projects"}]}
        ),
    )
    monkeypatch.setenv("GOCACHE", "/mnt/gc")
    with pytest.raises(RegistryError, match="outside the allow-list: .*projects"):
        load_registry(str(d), custom_dir="", discover=False, strict=True)
    # a custom cleaner is never skipped: its refused path is an error
    builtin = tmp_path / "builtin"
    _write_def(builtin, "ok.json", _minimal())
    custom = tmp_path / "custom"
    _write_def(
        custom,
        "c.json",
        _minimal(
            id="mine",
            option={"id": "mine.junk", "rating": "caution", "targets": [{"mode": "contents", "path": "{gocache}"}]},
        ),
    )
    reg = load_registry(str(builtin), custom_dir=str(custom), discover=False)
    assert reg.cleaner("mine") is None and reg.skipped == []
    assert any("under $HOME" in e for e in reg.errors)


def test_huggingface_prune_option(home):
    from headroom.infrastructure import commands

    reg = _strict()
    prune = reg.option("huggingface.prune")
    # fmt: off
    assert (prune.rating, prune.method, prune.command, prune.command_only) == (
        "caution", "command", "hf.prune", True)
    # fmt: on
    assert prune.overlap == "hf-hub" == reg.option("huggingface.models").overlap
    assert [t.path for t in prune.targets] == [str(home / ".cache/huggingface/hub")]
    assert "upper bound" in prune.description
    assert commands.COMMANDS["hf.prune"].args == ("cache", "prune", "-y")
    assert reg.option("yarn.berry").command is None
    assert reg.option("huggingface.models").targets[0].selector == "hf_models"


# --------------------------------------------------- docker.builder_old (G-28)
def test_docker_builder_old_option(home, monkeypatch):
    from headroom.infrastructure import commands

    reg = _strict()
    o = reg.option("docker.builder_old")
    assert (o.label, o.rating, o.method, o.command, o.command_only) == (
        "Build cache older than 7 days",
        "safe",
        "command",
        "docker.builder_old",
        True,
    )
    assert o.overlap == "build-cache" == reg.option("docker.builder").overlap
    assert o.probe == "docker_df:Build Cache"
    assert o.root_fallback == {"id": "docker.builder", "params": {"until_hours": 168}}
    assert reg.option("docker.builder_all").rating == "caution"
    monkeypatch.setattr(commands, "docker_accessible", lambda: True)
    monkeypatch.setattr(commands, "which", lambda tool: f"/usr/bin/{tool}")
    assert commands.resolve("docker.builder_old") == [
        "/usr/bin/docker",
        "builder",
        "prune",
        "-f",
        "--filter",
        "until=168h",
    ]


# ------------------------------------------------- field validation (G-21)
@pytest.mark.parametrize(
    "field,value,name",
    [
        ("keep_newest_n", "2", "keep_newest_n"),
        ("keep_newest_n", -1, "keep_newest_n"),
        ("keep_newest_n", 1.5, "keep_newest_n"),
        ("keep_newest_n", True, "keep_newest_n"),
        ("min_age_days", "30", "min_age_days"),
        ("min_age_days", "$nope", "min_age_days"),
        ("min_age_days", -0.5, "min_age_days"),
        ("min_age_days", True, "min_age_days"),
        ("exclude", "cache", "exclude"),
        ("exclude", ["a", 3], "exclude"),
        ("label", 5, "label"),
        ("description", ["x"], "description"),
    ],
)
def test_field_types_rejected(home, tmp_path, field, value, name):
    for where in ("option", "target"):
        d = tmp_path / f"defs-{where}"
        if where == "option":
            raw = _minimal(option={field: value})
        else:
            raw = _minimal(option={"targets": [{"mode": "contents", "path": "~/.cache/x", field: value}]})
            if field in ("label", "description"):
                continue
        _write_def(d, "x.json", raw)
        with pytest.raises(RegistryError, match=rf"x\.cache: {name}"):
            load_registry(str(d), custom_dir="", discover=False, strict=True)


@pytest.mark.parametrize(
    "field,value",
    [
        ("keep_newest_n", 0),
        ("keep_newest_n", 3),
        ("min_age_days", 0),
        ("min_age_days", 7),
        ("min_age_days", 0.5),
        ("min_age_days", "$history_days"),
        ("exclude", []),
        ("exclude", ["a*"]),
    ],
)
def test_valid_field_values_load(home, tmp_path, field, value):
    d = tmp_path / "defs"
    _write_def(d, "x.json", _minimal(option={field: value}))
    reg = load_registry(str(d), custom_dir="", discover=False, strict=True)
    assert reg.option("x.cache") is not None


def test_cleaner_label_and_process_names_validated(home, tmp_path):
    d = tmp_path / "defs"
    _write_def(d, "x.json", _minimal(label=3))
    with pytest.raises(RegistryError, match="x: label"):
        load_registry(str(d), custom_dir="", discover=False, strict=True)
    _write_def(d, "x.json", _minimal(running={"process_names": "firefox"}))
    with pytest.raises(RegistryError, match="process_names"):
        load_registry(str(d), custom_dir="", discover=False, strict=True)
    _write_def(d, "x.json", _minimal(running={"process_names": ["firefox", 7]}))
    with pytest.raises(RegistryError, match="process_names"):
        load_registry(str(d), custom_dir="", discover=False, strict=True)
    _write_def(d, "x.json", _minimal(running={"process_names": ["firefox"]}))
    assert load_registry(str(d), custom_dir="", discover=False, strict=True).option("x.cache")


# ------------------------------------------------------- '**' roots (G-36)
@pytest.mark.parametrize("path", ["~/Music/cache/**", "~/myapp/cache/**/x", "~/.local/share/**/x"])
def test_double_star_outside_cache_roots_rejected(home, tmp_path, path):
    d = tmp_path / "defs"
    _write_def(d, "x.json", _minimal(option={"targets": [{"mode": "glob", "path": path}]}))
    with pytest.raises(RegistryError, match=r"'\*\*' is only allowed under a cache root"):
        load_registry(str(d), custom_dir="", discover=False, strict=True)


@pytest.mark.parametrize("path", ["~/.cache/app/**/*.tmp", "~/.npm/**/x", "~/.gradle/caches/**/*.lock"])
def test_double_star_under_cache_roots_accepted(home, tmp_path, path):
    d = tmp_path / "defs"
    _write_def(d, "x.json", _minimal(option={"targets": [{"mode": "glob", "path": path}]}))
    assert load_registry(str(d), custom_dir="", discover=False, strict=True).option("x.cache")


# ------------------------------------------------------ dir mode (G-37)
def _dir_def(**target):
    return _minimal(option={"targets": [{"mode": "dir", "path": "~/.cache/x/*", **target}]})


def test_plain_dir_target_rejected(home, tmp_path):
    d = tmp_path / "defs"
    _write_def(d, "x.json", _dir_def())
    with pytest.raises(RegistryError, match=r"x\.cache: mode 'dir' needs a versioned/stale selector"):
        load_registry(str(d), custom_dir="", discover=False, strict=True)


@pytest.mark.parametrize(
    "target,option",
    [
        ({"selector": "snap_old_revisions"}, {}),
        ({"selector": "versions"}, {}),
        ({"selector": "stale_workspace"}, {}),
        ({"selector": "superseded_extensions"}, {}),
        ({"keep_newest_n": 1}, {}),
        ({"min_age_days": 30}, {}),
        ({"versioned": True}, {}),
        ({}, {"keep_newest_n": 2}),
        ({}, {"min_age_days": "$history_days"}),
    ],
)
def test_dir_target_accepted_forms(home, tmp_path, target, option):
    d = tmp_path / "defs"
    raw = _dir_def(**target)
    raw["options"][0].update(option)
    _write_def(d, "x.json", raw)
    reg = load_registry(str(d), custom_dir="", discover=False, strict=True)
    assert reg.option("x.cache").targets[0].versioned is bool(target.get("versioned", False))


def test_versioned_must_be_bool(home, tmp_path):
    d = tmp_path / "defs"
    _write_def(d, "x.json", _dir_def(versioned="yes"))
    with pytest.raises(RegistryError, match="versioned"):
        load_registry(str(d), custom_dir="", discover=False, strict=True)


def test_shipped_dir_targets_are_marked(home):
    reg = _strict()
    assert reg.option("android.system_images").targets[0].versioned is True
    assert reg.option("vscode.snap_revisions").targets[0].selector == "snap_old_revisions"


def test_custom_dir_target_needs_versioned(home, tmp_path):
    builtin = tmp_path / "builtin"
    _write_def(builtin, "ok.json", _minimal())
    custom = tmp_path / "custom"

    def mine(cid, **target):
        return _minimal(
            id=cid,
            option={
                "id": f"{cid}.junk",
                "rating": "caution",
                "targets": [{"mode": "dir", "path": f"~/myapp/{cid}/*", **target}],
            },
        )

    _write_def(custom, "plain.json", mine("plain"))
    _write_def(custom, "marked.json", mine("marked", versioned=True))
    reg = load_registry(str(builtin), custom_dir=str(custom), discover=False)
    assert reg.cleaner("plain") is None and reg.cleaner("marked") is not None
    assert any("plain.junk: mode 'dir'" in e for e in reg.errors)
    with pytest.raises(RegistryError, match="mode 'dir'"):
        load_registry(str(builtin), custom_dir=str(custom), discover=False, strict=True)
