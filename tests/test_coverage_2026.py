"""Cleaner coverage 2026: deny/allow lists, per-entry commands, gates, selectors, subtree protection.

Everything runs in the fake ``home`` (tmp_path); every external tool and probe is mocked, and
nothing here scans or sizes a real system path.
"""

import dataclasses
import os

import pytest

from headroom.domain import parsers, planner
from headroom.domain.command_specs import COMMANDS, render_args
from headroom.domain.models import Entry
from headroom.domain.paths import SafetyPolicy
from headroom.infrastructure import commands
from headroom.infrastructure.deleter import Deleter
from headroom.infrastructure.registry import default_data_dir, load_registry
from headroom.infrastructure.scanner import ScanContext, scan_option

from .conftest import fixture_text, write

SHA_A = "a" * 64
SHA_B = "b" * 64
SHA_C = "c" * 64
SHA_D = "d" * 64


# -- helpers --------------------------------------------------------------------------------


def _registry():
    return load_registry(default_data_dir(), custom_dir="", discover=False, strict=True)


def _scan(oid, **ctx_kw):
    """Scan one shipped option against the fake HOME; returns (registry, rows)."""
    reg = _registry()
    opt = reg.option(oid)
    ctx = ScanContext(policy=reg.policy, run_probes=False, known_dirs=reg.known_static_dirs(), **ctx_kw)
    return reg, scan_option(opt, reg.cleaner(opt.cleaner_id), ctx)


def _tools(monkeypatch, *present):
    """Only the named tools 'exist'; nothing is ever executed."""
    monkeypatch.setattr(commands, "which", lambda t: f"/usr/bin/{t}" if t in present else None)


def _runner(calls):
    def run_cmd(argv, **kw):
        calls.append((argv, kw))
        return commands.CommandResult(argv, 0, "", "")

    return run_cmd


def _clean(rows, policy, calls, **kw):
    plan = planner.build_plan(rows, dry_run=False)
    return plan, Deleter(policy, dry_run=False, run_command=_runner(calls), **kw).run(plan)


def _manifest(*digests):
    layers = ",".join(f'{{"digest":"sha256:{d}"}}' for d in digests[1:])
    return f'{{"config":{{"digest":"sha256:{digests[0]}"}},"layers":[{layers}]}}'


def _blob(models, sha, data=b"x" * 8192):
    return write(models / "blobs" / f"sha256-{sha}", data)


def _disk(path):
    return os.lstat(path).st_blocks * 512


# -- deny-list and allow-list -------------------------------------------------------------------

DENIED = [
    ".var/app/org.mozilla.firefox/.mozilla",
    ".thunderbird",
    "snap/thunderbird/common/.thunderbird",
    ".var/app/org.mozilla.Thunderbird/.thunderbird",
    ".cargo/bin",
    "go/bin",
    ".claude",
    ".claude/projects/p/s.jsonl",
    ".codex/auth.json",
    ".codex/sessions",
    ".codex/history.jsonl",
    ".gemini",
    ".copilot/session.json",
    ".config/github-copilot",
    ".ollama/id_ed25519",
    ".ollama/id_ed25519.pub",
    ".lmstudio/conversations",
    ".lmstudio/config-presets",
    ".cache/app/token",
    ".cache/app/stored_tokens",
    ".cache/app/deep/er/auth.json",
    ".cache/app/deep/my-credentials.json",
    ".cache/app/deep/er/cert.pem",
]


@pytest.mark.parametrize("rel", DENIED)
def test_new_denied_path_families(home, policy, rel):
    assert policy.is_denied(str(home / rel))
    assert not policy.check(str(home / rel))


def test_deny_does_not_overreach_into_named_cache_children(home, policy):
    # the credential globs only cover credentials: ordinary cache files stay deletable
    assert not policy.is_denied(str(home / ".cache/app/blob.bin"))
    assert not policy.is_denied(str(home / ".cache/app/deep/er/data.json"))
    # .copilot/logs is the one allowed corner of .copilot
    assert not policy.is_denied(str(home / ".copilot/logs"))
    assert policy.is_denied(str(home / ".copilot/other"))


ALLOWED = [
    ".ollama/models/manifests/x",
    ".lmstudio/models/pub/m",
    ".rustup/toolchains/stable",
    ".rustup/tmp/x",
    ".rustup/downloads/x",
    ".bun/install/cache/x",
    ".vscode-cpptools/ipch",
    ".codex/log/a.log",
    ".copilot/logs/a.log",
    ".local/share/Steam/steamapps/shadercache/1",
    ".local/share/Steam/config/htmlcache/x",
    ".var/app/com.valvesoftware.Steam/.local/share/Steam/steamapps/shadercache/1",
]


@pytest.mark.parametrize("rel", ALLOWED)
def test_new_allow_roots_are_reachable(home, policy, rel):
    write(home / rel, b"x" * 10)
    assert policy.root_for(str(home / rel)) is not None
    assert policy.check(str(home / rel))


def test_deny_wins_over_allow(home, policy):
    # .cache is allowed, but a credential below it is not
    write(home / ".cache/app/auth.json")
    assert policy.root_for(str(home / ".cache/app/auth.json")) is not None
    assert not policy.check(str(home / ".cache/app/auth.json"))


# -- render_args ----------------------------------------------------------------------------------

BAZEL = "/home/u/.cache/bazel/_bazel_u/" + "0123456789abcdef" * 2


@pytest.mark.parametrize(
    "cid,entry,argv",
    [
        ("ollama.rm", "llama3.2:3b", ("rm", "llama3.2:3b")),
        ("ollama.rm", "user/model:tag", ("rm", "user/model:tag")),
        ("ollama.rm", "hf.co/user/Model-GGUF:Q4_K_M", ("rm", "hf.co/user/Model-GGUF:Q4_K_M")),
        ("rustup.uninstall", "nightly-2025-01-01-x86_64-unknown-linux-gnu",
         ("toolchain", "uninstall", "nightly-2025-01-01-x86_64-unknown-linux-gnu")),
        ("bazel.expunge", BAZEL, (f"--output_base={BAZEL}", "clean", "--expunge")),
    ],
)  # fmt: skip
def test_render_args_good_entries(cid, entry, argv):
    assert render_args(COMMANDS[cid], entry) == argv


@pytest.mark.parametrize(
    "cid,entry",
    [
        ("ollama.rm", None),
        ("ollama.rm", ""),
        ("ollama.rm", "-rf:x"),
        ("ollama.rm", "a b:c"),
        ("ollama.rm", "a\tb:c"),
        ("ollama.rm", "a\nb:c"),
        ("ollama.rm", "a/../b:c"),
        ("ollama.rm", "model:t\x00ag"),
        ("ollama.rm", "notag"),
        ("ollama.rm", "$(x):1"),
        ("ollama.rm", "a;b:1"),
        ("rustup.uninstall", "-beta"),
        ("rustup.uninstall", "beta toolchain"),
        ("rustup.uninstall", "a/b"),
        ("rustup.uninstall", ".."),
        ("bazel.expunge", "/x/_bazel_u/short"),
        ("bazel.expunge", "relative/_bazel_u/" + "a" * 32),
        ("bazel.expunge", BAZEL + "/../" + "a" * 32),
        ("bazel.expunge", BAZEL.upper()),
        ("bazel.expunge", "/home/u/../../tmp/_bazel_x/" + "a" * 32),
        ("rustup.uninstall", "1..2"),
    ],
)
def test_render_args_rejects_bad_entries(cid, entry):
    with pytest.raises(ValueError):
        render_args(COMMANDS[cid], entry)


def test_render_args_entry_on_a_non_entry_spec_is_an_error():
    with pytest.raises(ValueError):
        render_args(COMMANDS["podman.prune"], "x")
    assert render_args(COMMANDS["podman.prune"], None) == ("system", "prune", "-f")
    assert render_args(COMMANDS["ccache.clear"], None) == ("-C",)


def test_new_command_ids_exact():
    assert COMMANDS["podman.prune_all"].args == ("system", "prune", "-a", "-f")
    assert COMMANDS["sccache.stop"].then_delete and COMMANDS["sccache.stop"].timeout == 60
    assert COMMANDS["precommit.gc"].args == ("gc",)
    assert COMMANDS["mise.prune"].args == ("cache", "prune")
    assert COMMANDS["conan.clean"].args == ("cache", "clean", "*")
    assert COMMANDS["bazel.expunge"].entry_kind == "path"
    assert COMMANDS["bazel.expunge"].cwd_from == "bazel_workspace"


# -- parsers --------------------------------------------------------------------------------------


def test_rustup_settings_parsers_on_fixture():
    text = fixture_text("coverage_2026/rustup_settings.toml")
    assert parsers.parse_rustup_default(text) == "stable-x86_64-unknown-linux-gnu"
    assert parsers.parse_rustup_pinned(text) == {"nightly-2025-01-01-x86_64-unknown-linux-gnu", "1.75.0"}
    assert parsers.parse_rustup_default("") is None
    assert parsers.parse_rustup_pinned("version = 12\n") == set()


def test_version_and_manifest_parsers_edges():
    assert parsers.parse_docker_api_version("1.43\n") == (1, 43)
    assert parsers.parse_docker_api_version("garbage") is None
    assert parsers.parse_hf_version("huggingface_hub version: 1.2.0") == (1, 2, 0)
    assert parsers.parse_hf_version("0.36.0") == (0, 36, 0)
    assert parsers.parse_hf_version("nothing") is None
    assert parsers.ollama_manifest_digests(_manifest(SHA_A, SHA_B)) == [f"sha256:{SHA_A}", f"sha256:{SHA_B}"]
    assert parsers.ollama_manifest_digests("{not json") == []
    assert parsers.bazel_workspace_of("/home/u/ws\n") == "/home/u/ws"
    assert parsers.bazel_workspace_of("") is None


# -- gates ------------------------------------------------------------------------------------------


def _probe_tools(monkeypatch, *, docker=None, hf=None):
    """Mock the version probes at the process boundary (``commands.run``)."""
    seen = []

    def run(argv, timeout=600, input_text=None, env=None, cwd=None):
        seen.append(argv)
        out = {"docker": docker, "hf": hf}.get(os.path.basename(argv[0]))
        if out is None:
            return commands.CommandResult(argv, 1, "", "unreachable")
        return commands.CommandResult(argv, 0, out, "")

    _tools(monkeypatch, "docker", "hf")
    monkeypatch.setattr(commands, "docker_accessible", lambda: True)
    monkeypatch.setattr(commands, "run", run)
    return seen


@pytest.mark.parametrize("api,ok", [("1.41\n", False), ("1.42\n", True), ("1.43\n", True), ("garbage", False)])
def test_docker_volumes_gate_from_probe_output(monkeypatch, api, ok):
    _probe_tools(monkeypatch, docker=api)
    argv = commands.resolve("docker.volumes")
    assert argv == (["/usr/bin/docker", "volume", "prune", "-f"] if ok else None)
    reason = commands.gate_failure("docker_api>=1.42")
    assert (reason is None) is ok
    if not ok:
        assert "1.42" in reason


@pytest.mark.parametrize("ver,ok", [("0.36.0\n", False), ("huggingface_hub version: 1.0.0\n", True), ("1.2.0\n", True)])
def test_hf_prune_gate_from_probe_output(monkeypatch, ver, ok):
    _probe_tools(monkeypatch, hf=ver)
    assert (commands.resolve("hf.prune") is not None) is ok
    assert (commands.gate_failure("hf>=1.0") is None) is ok


def test_gate_probe_runs_once_per_scan_cache(monkeypatch):
    seen = _probe_tools(monkeypatch, docker="1.43\n")
    cache = {}
    for _ in range(3):
        assert commands.gate_failure("docker_api>=1.42", cache) is None
    assert len(seen) == 1 and seen[0][1:] == ["version", "--format", "{{.Server.APIVersion}}"]


def test_unknown_gate_fails_closed(monkeypatch):
    _tools(monkeypatch)
    assert commands.gate_failure("nonsense>=1.0")
    assert commands.gate_failure("docker_api>>1")


@pytest.mark.parametrize("api", ["1.41\n", "garbage", None])
def test_gated_docker_volumes_has_no_command_and_no_root_action(home, monkeypatch, api):
    """Fail closed even with the root helper available: no command, no root_fallback."""
    if api is None:  # the daemon cannot be reached: the probe is unknown
        _tools(monkeypatch, "docker")
        monkeypatch.setattr(commands, "docker_accessible", lambda: False)
    else:
        _probe_tools(monkeypatch, docker=api)
    _reg, rows = _scan("docker.volumes", helper_available=True)
    assert len(rows) == 1
    assert rows[0].commands == [] and rows[0].root_actions == []
    assert "1.42" in (rows[0].unavailable or "")
    assert not planner.build_plan(rows, dry_run=False).items


def test_ungated_docker_volumes_all_keeps_its_root_fallback(home, monkeypatch):
    _tools(monkeypatch)
    monkeypatch.setattr(commands, "docker_accessible", lambda: False)
    _reg, rows = _scan("docker.volumes_all", helper_available=True)
    assert rows[0].root_actions and rows[0].unavailable is None


def test_docker_volumes_available_on_new_engine(home, monkeypatch):
    _probe_tools(monkeypatch, docker="1.43\n")
    _reg, rows = _scan("docker.volumes", helper_available=True)
    assert rows[0].commands == [["/usr/bin/docker", "volume", "prune", "-f"]] and rows[0].unavailable is None


def test_huggingface_prune_unavailable_on_old_hf(home, monkeypatch):
    write(home / ".cache/huggingface/hub/models--a--b/blobs/x", b"x" * 5000)
    _probe_tools(monkeypatch, hf="0.36.0\n")
    _reg, rows = _scan("huggingface.prune")
    assert rows and all(not r.commands and r.unavailable for r in rows)
    _probe_tools(monkeypatch, hf="1.2.0\n")
    _reg, rows = _scan("huggingface.prune")
    assert rows and rows[0].commands == [["/usr/bin/hf", "cache", "prune", "-y"]]


# -- selectors: Ollama ------------------------------------------------------------------------------


def _ollama_tree(home):
    models = home / ".ollama/models"
    base = models / "manifests/registry.ollama.ai"
    write(base / "library/alpha/latest", _manifest(SHA_A, SHA_C, SHA_D))  # config, shared, own
    write(base / "library/beta/7b", _manifest(SHA_B, SHA_C))  # config, shared
    write(base / "someone/gamma/v1", _manifest(SHA_B))
    write(models / "manifests/hf.co/user/Model-GGUF/Q4_K_M", _manifest(SHA_B))
    for sha, size in ((SHA_A, 8192), (SHA_B, 4096), (SHA_C, 40960), (SHA_D, 20480)):
        _blob(models, sha, b"x" * size)
    return models


def test_ollama_rows_refs_and_exclusive_sizes(home, monkeypatch):
    models = _ollama_tree(home)
    _tools(monkeypatch, "ollama")
    _reg, rows = _scan("ollama.models")
    by_ref = {r.entries[0].ref: r for r in rows}
    assert set(by_ref) == {"alpha:latest", "beta:7b", "someone/gamma:v1", "hf.co/user/Model-GGUF:Q4_K_M"}
    assert {r.key for r in rows} == {f"ollama.models:{ref}" for ref in by_ref}
    blob = lambda sha: str(models / "blobs" / f"sha256-{sha}")  # noqa: E731
    # SHA_C is used by alpha and beta: neither row counts it, the apparent size does
    assert by_ref["alpha:latest"].size == _disk(blob(SHA_A)) + _disk(blob(SHA_D))
    assert by_ref["alpha:latest"].apparent == 8192 + 40960 + 20480
    assert by_ref["beta:7b"].size == 0 and by_ref["beta:7b"].apparent == 4096 + 40960
    # SHA_B is shared by three models
    assert by_ref["someone/gamma:v1"].size == 0 and by_ref["someone/gamma:v1"].apparent == 4096


def test_ollama_registry_host_is_never_dropped(home, monkeypatch):
    _ollama_tree(home)
    _tools(monkeypatch, "ollama")
    _reg, rows = _scan("ollama.models")
    refs = {r.entries[0].ref for r in rows}
    assert "hf.co/user/Model-GGUF:Q4_K_M" in refs  # host kept, capitals kept
    assert "someone/gamma:v1" in refs  # non-library ollama namespace
    assert "alpha:latest" in refs  # library namespace is implicit
    assert "Model-GGUF:Q4_K_M" not in refs and "user/Model-GGUF:Q4_K_M" not in refs


def test_ollama_delete_plans_only_ollama_rm_and_keeps_every_file(home, monkeypatch):
    models = _ollama_tree(home)
    before = sorted(str(p) for p in models.rglob("*"))
    _tools(monkeypatch, "ollama")
    reg, rows = _scan("ollama.models")
    row = next(r for r in rows if r.entries[0].ref == "hf.co/user/Model-GGUF:Q4_K_M")
    assert row.commands == [["/usr/bin/ollama", "rm", "hf.co/user/Model-GGUF:Q4_K_M"]]
    calls = []
    plan, rep = _clean([row], reg.policy, calls)
    assert plan.items[0].commands == [["/usr/bin/ollama", "rm", "hf.co/user/Model-GGUF:Q4_K_M"]]
    assert [c[0] for c in calls] == [["/usr/bin/ollama", "rm", "hf.co/user/Model-GGUF:Q4_K_M"]]
    assert rep.items[0].errors == 0
    assert sorted(str(p) for p in models.rglob("*")) == before  # the tool deletes; Headroom never does


def test_ollama_missing_tool_makes_rows_unavailable(home, monkeypatch):
    _ollama_tree(home)
    _tools(monkeypatch)
    _reg, rows = _scan("ollama.models")
    assert rows and all(not r.commands and "ollama" in (r.unavailable or "") for r in rows)
    assert not planner.build_plan(rows, dry_run=False).items


def test_ollama_skips_bad_manifest_json_and_unsafe_names(home, monkeypatch):
    models = home / ".ollama/models"
    write(models / "manifests/registry.ollama.ai/library/ok/1", "{not json")
    write(models / "manifests/registry.ollama.ai/library/-rf/1", _manifest(SHA_A))
    _tools(monkeypatch, "ollama")
    _reg, rows = _scan("ollama.models")
    assert [r.entries[0].ref for r in rows] == ["ok:1"]  # unparsable manifest: listed, nothing sized
    assert rows[0].size == 0


def test_ollama_service_models_is_report_only_and_never_reads_the_system_path(home, tmp_path):
    reg = _registry()
    opt = reg.option("ollama.service_models")
    assert opt.report_only and opt.method == "report" and opt.probe_paths == ["/usr/share/ollama/.ollama/models"]
    fake = tmp_path / "svc-models"
    write(fake / "blobs/sha256-x", b"x" * 8192)
    safe = dataclasses.replace(opt, probe_paths=[str(fake)])  # never the real /usr/share path
    ctx = ScanContext(policy=reg.policy, run_probes=False)
    (row,) = scan_option(safe, reg.cleaner(opt.cleaner_id), ctx)
    assert row.size >= 8192 and row.option.report_only and not row.selectable
    assert not planner.build_plan([row], dry_run=False).items


# -- selectors: rustup ----------------------------------------------------------------------------------


def _toolchains(home, *names, settings=None):
    for n in names:
        write(home / ".rustup/toolchains" / n / "bin/rustc")
    if settings is not None:
        write(home / ".rustup/settings.toml", settings)


def _tc_refs(home, monkeypatch):
    _tools(monkeypatch, "rustup")
    reg, rows = _scan("rustup.toolchains")
    return reg, rows, sorted(r.entries[0].ref for r in rows)


def test_rustup_default_and_pinned_toolchains_are_excluded(home, monkeypatch):
    stable = "stable-x86_64-unknown-linux-gnu"
    nightly = "nightly-2025-01-01-x86_64-unknown-linux-gnu"
    _toolchains(home, stable, nightly, "1.75.0", "beta-x86_64-unknown-linux-gnu", "1.60.0",
                settings=fixture_text("coverage_2026/rustup_settings.toml"))  # fmt: skip
    _reg, rows, refs = _tc_refs(home, monkeypatch)
    assert refs == ["1.60.0", "beta-x86_64-unknown-linux-gnu"]  # default + [overrides] kept
    assert rows[0].commands == [["/usr/bin/rustup", "toolchain", "uninstall", "1.60.0"]]


def test_rustup_toolchain_env_excludes_exact_and_prefix(home, monkeypatch):
    stable = "stable-x86_64-unknown-linux-gnu"
    _toolchains(home, stable, "stable", "beta-x86_64-unknown-linux-gnu", "stabler-x86_64-unknown-linux-gnu")
    monkeypatch.setenv("RUSTUP_TOOLCHAIN", "stable")
    _reg, _rows, refs = _tc_refs(home, monkeypatch)
    assert refs == ["beta-x86_64-unknown-linux-gnu", "stabler-x86_64-unknown-linux-gnu"]
    monkeypatch.delenv("RUSTUP_TOOLCHAIN")
    _reg, _rows, refs = _tc_refs(home, monkeypatch)
    assert len(refs) == 4  # nothing excluded without a default, pin or env value


def test_rustup_uninstall_runs_only_the_command(home, monkeypatch):
    _toolchains(home, "1.60.0", "1.61.0")
    _tools(monkeypatch, "rustup")
    reg, rows = _scan("rustup.toolchains")
    calls = []
    _clean(rows, reg.policy, calls)
    assert sorted(c[0] for c in calls) == [
        ["/usr/bin/rustup", "toolchain", "uninstall", "1.60.0"],
        ["/usr/bin/rustup", "toolchain", "uninstall", "1.61.0"],
    ]
    assert (home / ".rustup/toolchains/1.60.0/bin/rustc").exists()


def test_rustup_tmp_is_a_plain_delete(home):
    write(home / ".rustup/tmp/a", b"x" * 100)
    write(home / ".rustup/downloads/b", b"x" * 100)
    reg, rows = _scan("rustup.tmp")
    _plan, rep = _clean(rows, reg.policy, [])
    assert rep.items[0].errors == 0
    assert os.listdir(home / ".rustup/tmp") == [] and os.listdir(home / ".rustup/downloads") == []


# -- selectors: Bazel ---------------------------------------------------------------------------------


def _bazel_tree(home, tmp_path, live=True):
    root = home / ".cache/bazel/_bazel_user"
    ws = tmp_path / "workspace"
    ws.mkdir(exist_ok=True)
    live_base = root / ("a" * 32)
    orphan = root / ("b" * 32)
    write(live_base / "DO_NOT_BUILD_HERE", str(ws) + "\n")
    write(live_base / "execroot/x", b"x" * 100)
    write(orphan / "DO_NOT_BUILD_HERE", "/nonexistent/headroom/ws\n")
    write(orphan / "execroot/y", b"y" * 100)
    (root / "install").mkdir()
    (root / "cache").mkdir()
    return root, live_base, orphan, ws


def test_bazel_live_base_plans_expunge_in_workspace_and_orphan_is_report_only(home, tmp_path, monkeypatch):
    _root, live, orphan, ws = _bazel_tree(home, tmp_path)
    _tools(monkeypatch, "bazel")
    reg, rows = _scan("bazel.output_bases")
    by = {os.path.basename(r.entries[0].path): r for r in rows}
    assert set(by) == {"a" * 32, "b" * 32}  # install and cache are skipped
    live_row, orphan_row = by["a" * 32], by["b" * 32]
    assert live_row.commands == [["/usr/bin/bazel", f"--output_base={live}", "clean", "--expunge"]]
    assert live_row.entries[0].cwd == str(ws) and not live_row.report_only
    assert orphan_row.report_only and not orphan_row.commands and not orphan_row.selectable
    assert "orphaned" in orphan_row.label and "/nonexistent/headroom/ws" in orphan_row.label
    assert f"bazel --output_base={orphan} clean --expunge" in orphan_row.label
    plan = planner.build_plan(rows, dry_run=False)
    assert [i.result.key for i in plan.items] == [live_row.key]
    assert plan.items[0].commands == [["/usr/bin/bazel", f"--output_base={live}", "clean", "--expunge"]]
    calls = []
    Deleter(reg.policy, dry_run=False, run_command=_runner(calls)).run(plan)
    assert calls == [
        (["/usr/bin/bazel", f"--output_base={live}", "clean", "--expunge"], {"timeout": 600, "cwd": str(ws)})
    ]
    assert (orphan / "execroot/y").exists() and (live / "execroot/x").exists()


def test_bazel_workspace_gone_at_run_time_refuses(home, tmp_path, monkeypatch):
    _root, live, _orphan, ws = _bazel_tree(home, tmp_path)
    _tools(monkeypatch, "bazel")
    reg, rows = _scan("bazel.output_bases")
    row = next(r for r in rows if not r.report_only)
    os.rmdir(ws)
    calls = []
    _plan, rep = _clean([row], reg.policy, calls)
    assert calls == [] and rep.items[0].errors == 1 and (live / "execroot/x").exists()


def test_forced_orphan_entry_is_refused(home, tmp_path, monkeypatch):
    _root, _live, orphan, _ws = _bazel_tree(home, tmp_path)
    _tools(monkeypatch, "bazel")
    reg, rows = _scan("bazel.output_bases")
    orphan_row = next(r for r in rows if r.report_only)
    forced = planner.PlanItem(
        result=orphan_row, entries=orphan_row.entries, commands=[["/usr/bin/bazel", "x"]], root_actions=[]
    )
    calls = []
    rep = Deleter(reg.policy, dry_run=False, run_command=_runner(calls)).run(
        planner.CleanPlan(items=[forced], dry_run=False)
    )
    assert calls == [] and rep.items[0].errors == 1 and (orphan / "execroot/y").exists()


# -- selectors: Deno (real, non-dry delete in the fake HOME) ---------------------------------------------


def test_deno_cache_delete_keeps_location_data(home):
    write(home / ".cache/deno/deps/https/x", b"x" * 100)
    write(home / ".cache/deno/gen/y", b"x" * 100)
    write(home / ".cache/deno/location_data/abc/local_storage", b"keep")
    reg, rows = _scan("deno.cache")
    assert rows[0].option.command is None  # raw delete: `deno clean` would take location_data too
    _plan, rep = _clean(rows, reg.policy, [])
    assert rep.items[0].errors == 0
    assert (home / ".cache/deno/location_data/abc/local_storage").read_bytes() == b"keep"
    assert not (home / ".cache/deno/deps").exists() and not (home / ".cache/deno/gen").exists()


# -- subtree protection ----------------------------------------------------------------------------------


def _protected_tree(home):
    app = home / ".cache/app"
    keep = [
        write(app / "auth.json", b"secret"),
        write(app / "stored_tokens", b"secret"),
        write(app / "x/key.pem", b"secret"),
        write(app / "y/my-credentials.json", b"secret"),
    ]
    junk = [write(app / "blob.bin", b"x" * 5000), write(app / "x/data.bin", b"x" * 5000), write(app / "z/q", b"x")]
    return app, keep, junk


def test_real_delete_keeps_credential_descendants_and_reports_them(home):
    app, keep, junk = _protected_tree(home)
    reg, rows = _scan("other-caches.child")
    _plan, rep = _clean(rows, reg.policy, [])
    assert all(os.path.exists(p) for p in keep)
    assert not any(os.path.exists(p) for p in junk)
    assert not (app / "z").exists()  # emptied directories without protected children go
    assert (app / "x").is_dir() and (app / "y").is_dir() and app.is_dir()  # parents of kept items stay
    assert rep.items[0].skipped == len(keep)
    assert rep.items[0].errors == 0


def test_dry_run_reports_the_same_kept_items_and_removes_nothing(home):
    app, keep, junk = _protected_tree(home)
    reg, rows = _scan("other-caches.child")
    plan = planner.build_plan(rows, dry_run=True)
    rep = Deleter(reg.policy, dry_run=True).run(plan)
    assert all(os.path.exists(p) for p in keep + junk)
    assert rep.items[0].skipped == len(keep)


def test_protection_applies_outside_the_cache_root_too(home):
    from headroom.domain.models import CleanerDef, Option, Target

    app = home / ".var/app/org.mozilla.firefox"
    keep = write(app / ".mozilla/firefox/places.sqlite", b"profile")
    write(app / "cache/a.bin", b"x" * 5000)
    opt = Option(id="t.flatpak", label="T", description="", rating="safe", targets=[Target("dir", str(app))])
    c = CleanerDef(id="t", label="T", category="User Caches", options=[opt])
    policy = SafetyPolicy()
    rows = scan_option(opt, c, ScanContext(policy=policy, run_probes=False))
    _plan, rep = _clean(rows, policy, [])
    assert os.path.exists(keep) and not (app / "cache").exists()
    assert rep.items[0].skipped == 1 and rep.items[0].errors == 0


# -- per-entry command run-time re-validation -------------------------------------------------------------


def _forced_item(home, policy, cmd, rel, kind, ref, **kw):
    target = home / rel
    if kind == "dir":
        target.mkdir(parents=True)
    else:
        write(target, b"x")
    from headroom.domain.models import CleanerDef, Option, ScanResult

    opt = Option(id=cmd, label=cmd, description="", rating="caution", method="command", command=cmd,
                 command_only=True, split=True)  # fmt: skip
    e = Entry(path=str(target), root=policy.root_for(str(target)) or str(home), kind=kind, ref=ref,
              action="command", **kw)  # fmt: skip
    r = ScanResult(key=cmd, option=opt, cleaner=CleanerDef("c", "C", "Developer Caches", [opt]), label=cmd,
                   entries=[e], commands=[["/usr/bin/x"]])  # fmt: skip
    item = planner.PlanItem(result=r, entries=[e], commands=[["/usr/bin/x"]], root_actions=[])
    return planner.CleanPlan(items=[item], dry_run=False), target


@pytest.mark.parametrize(
    "cmd,rel,kind,ref",
    [
        ("ollama.rm", ".ollama/models/manifests/registry.ollama.ai/library/m/1", "file", "-rf:1"),
        ("ollama.rm", ".ollama/models/manifests/registry.ollama.ai/library/m/1", "file", "m:1 extra"),
        ("ollama.rm", ".ollama/models/manifests/registry.ollama.ai/library/m/1", "file", None),
        ("rustup.uninstall", ".rustup/toolchains/beta", "dir", "beta/../stable"),
        ("rustup.uninstall", ".rustup/toolchains/beta", "dir", "-beta"),
        ("rustup.uninstall", ".rustup/toolchains/-beta", "dir", "-beta"),
        ("bazel.expunge", ".cache/bazel/_bazel_user/" + "a" * 32, "dir", "relative/_bazel_user/" + "a" * 32),
    ],
)  # fmt: skip
def test_deleter_refuses_a_tampered_entry_and_never_falls_back_to_deletion(
    home, policy, monkeypatch, cmd, rel, kind, ref
):
    _tools(monkeypatch, "ollama", "rustup", "bazel")
    plan, target = _forced_item(home, policy, cmd, rel, kind, ref, cwd=str(home))
    calls = []
    rep = Deleter(policy, dry_run=False, run_command=_runner(calls)).run(plan)
    assert calls == [] and rep.items[0].errors == 1 and target.exists()


# -- report-only agent transcripts --------------------------------------------------------------------------


def test_agent_transcripts_are_sized_but_never_deletable(home):
    write(home / ".claude/projects/p/s.jsonl", b"x" * 9000)
    write(home / ".codex/sessions/2026/s.jsonl", b"x" * 9000)
    write(home / ".gemini/tmp/h/chat", b"x" * 9000)
    reg, rows = _scan("agents.transcripts")
    assert len(rows) == 1 and rows[0].option.report_only and rows[0].size >= 3 * 9000
    assert not rows[0].selectable and not rows[0].commands and not rows[0].root_actions
    assert not planner.build_plan(rows, dry_run=False).items
    # a forced plan item for them is refused: the paths are denied and the row is report-only
    for rel in (".claude/projects/p/s.jsonl", ".codex/sessions/2026/s.jsonl", ".gemini/tmp/h/chat"):
        target = home / rel
        e = Entry(path=str(target), root=str(home), kind="file", action="delete")
        forced = planner.PlanItem(result=rows[0], entries=[e], commands=[], root_actions=[])
        rep = Deleter(reg.policy, dry_run=False).run(planner.CleanPlan(items=[forced], dry_run=False))
        assert rep.items[0].errors == 1 and target.exists()
    e = Entry(path=str(home / ".claude/projects/p/s.jsonl"), root=str(home), kind="file", report_only=True)
    forced = planner.PlanItem(result=rows[0], entries=[e], commands=[], root_actions=[])
    rep = Deleter(reg.policy, dry_run=False).run(planner.CleanPlan(items=[forced], dry_run=False))
    assert rep.items[0].errors == 1 and (home / ".claude/projects/p/s.jsonl").exists()


def test_deleter_refuses_a_report_only_entry_on_an_allowed_path(home, policy):
    from headroom.domain.models import CleanerDef, Option, ScanResult

    target = write(home / ".cache/x/f", b"x" * 100)
    assert policy.root_for(target)  # allowed, not deny-listed: only report_only can block it
    opt = Option(id="t.r", label="t", description="", rating="caution", method="report", report_only=True)
    e = Entry(path=target, root=policy.root_for(target), kind="file", action="delete", report_only=True)
    r = ScanResult(key="t.r", option=opt, cleaner=CleanerDef("c", "C", "User Caches", [opt]), label="t", entries=[e])
    item = planner.PlanItem(result=r, entries=[e], commands=[], root_actions=[])
    rep = Deleter(policy, dry_run=False).run(planner.CleanPlan(items=[item], dry_run=False))
    assert rep.items[0].errors == 1 and os.path.exists(target)


# -- strict registry ------------------------------------------------------------------------------------------

OPTIONS = {
    "cpptools.ipch": ("safe", "delete"),
    "chrome.ondevice_model": ("caution", "delete"),
    "chromium.ondevice_model": ("caution", "delete"),
    "edge.ondevice_model": ("caution", "delete"),
    "ollama.models": ("caution", "command"),
    "ollama.service_models": ("caution", "report"),
    "lmstudio.models": ("caution", "delete"),
    "rustup.toolchains": ("caution", "command"),
    "rustup.tmp": ("safe", "delete"),
    "bazel.output_bases": ("caution", "command"),
    "ccache.cache": ("safe", "delete"),
    "sccache.cache": ("safe", "delete"),
    "bun.cache": ("caution", "delete"),
    "deno.cache": ("safe", "delete"),
    "precommit.cache": ("safe", "delete"),
    "mise.cache": ("safe", "delete"),
    "conan.cache": ("safe", "command"),
    "vcpkg.archives": ("safe", "delete"),
    "agents.logs": ("caution", "delete"),
    "agents.transcripts": ("caution", "report"),
    "steam.shadercache": ("safe", "delete"),
    "steam.htmlcache": ("caution", "delete"),
    "podman.prune": ("caution", "command"),
    "podman.prune_all": ("advanced", "command"),
    "yarn.berry": ("safe", "delete"),
}


@pytest.mark.parametrize("oid", sorted(OPTIONS))
def test_new_options_have_their_specified_rating_and_method(home, oid):
    opt = _registry().option(oid)
    assert (opt.rating, opt.method) == OPTIONS[oid]


def test_command_options_name_their_allow_listed_command(home):
    reg = _registry()
    expected = {
        "ollama.models": "ollama.rm",
        "rustup.toolchains": "rustup.uninstall",
        "bazel.output_bases": "bazel.expunge",
        "ccache.cache": "ccache.clear",
        "sccache.cache": "sccache.stop",
        "precommit.cache": "precommit.gc",
        "mise.cache": "mise.prune",
        "conan.cache": "conan.clean",
        "podman.prune": "podman.prune",
        "podman.prune_all": "podman.prune_all",
    }
    for oid, cid in expected.items():
        assert reg.option(oid).command == cid, oid
    assert reg.option("deno.cache").command is None
    assert reg.option("yarn.berry").command is None  # no longer yarn.clean_mirror
    for oid in ("ollama.models", "rustup.toolchains", "bazel.output_bases", "conan.cache", "podman.prune"):
        assert reg.option(oid).command_only, oid


def test_generic_cache_row_excludes_the_new_named_children(home):
    excl = _registry().option("other-caches.child").targets[0].exclude
    for name in ("vscode-cpptools", "bazel", "ccache", "sccache", "deno", "pre-commit", "mise", "vcpkg"):
        assert name in excl, name
    # and it really leaves those directories to their own rows
    write(home / ".cache/deno/x", b"x" * 5000)
    write(home / ".cache/ordinary/x", b"x" * 5000)
    _reg, rows = _scan("other-caches.child")
    assert [r.key for r in rows] == ["other-caches.child:ordinary"]


@pytest.mark.parametrize("name", ["chromium_app.json", "electron_editor.json"])
def test_templates_target_graphite_dawn_cache(name):
    import json

    path = os.path.join(default_data_dir(), "_templates", name)
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    targets: list[str] = []
    stack = [data]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if "targets" in node:
                targets += [t["path"] for t in node["targets"]]
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    assert any("GraphiteDawnCache" in t for t in targets)
