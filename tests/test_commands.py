"""Command allow-list and the read-only cache-location lookup (no real tool is ever run)."""

import pytest

from headroom.infrastructure import commands


def _fake_run(result, calls):
    def run(argv, timeout=600, input_text=None, env=None):
        calls.append((argv, timeout, input_text))
        return result

    return run


def _ok(out):
    return commands.CommandResult(["x"], 0, out, "")


@pytest.mark.parametrize(
    "kind,tool,args",
    [
        ("gocache", "go", ["env", "GOCACHE"]),
        ("gomodcache", "go", ["env", "GOMODCACHE"]),
        ("yarn_cache", "yarn", ["cache", "dir"]),
    ],
)
def test_tool_cache_dir_argv_timeout_and_closed_stdin(monkeypatch, kind, tool, args):
    calls = []
    monkeypatch.setattr(commands, "which", lambda t: f"/opt/bin/{t}")
    monkeypatch.setattr(commands, "run", _fake_run(_ok("/home/u/.cache/x\n"), calls))
    assert commands.tool_cache_dir(kind) == "/home/u/.cache/x"
    assert calls == [([f"/opt/bin/{tool}", *args], 5, "")]


def test_tool_cache_dir_takes_last_line(monkeypatch):
    monkeypatch.setattr(commands, "which", lambda t: "/opt/bin/yarn")
    monkeypatch.setattr(commands, "run", _fake_run(_ok("corepack: downloading\n/c/dir\n"), []))
    assert commands.tool_cache_dir("yarn_cache") == "/c/dir"


@pytest.mark.parametrize(
    "result",
    [
        commands.CommandResult(["x"], 1, "/p\n", "boom"),
        commands.CommandResult(["x"], -1, "/p\n", "timed out", timed_out=True),
        commands.CommandResult(["x"], 0, "", ""),
        commands.CommandResult(["x"], 0, "  \n", ""),
        commands.CommandResult(["x"], 0, "relative/dir\n", ""),
    ],
)
def test_tool_cache_dir_falls_through(monkeypatch, result):
    monkeypatch.setattr(commands, "which", lambda t: "/opt/bin/" + t)
    monkeypatch.setattr(commands, "run", _fake_run(result, []))
    assert commands.tool_cache_dir("gocache") is None


def test_tool_cache_dir_missing_tool_spawns_nothing(monkeypatch):
    def boom(*a, **k):
        raise AssertionError("must not run")

    monkeypatch.setattr(commands, "which", lambda t: None)
    monkeypatch.setattr(commands, "run", boom)
    assert commands.tool_cache_dir("gocache") is None
    assert commands.tool_cache_dir("unknown-kind") is None


def test_tool_cache_dir_really_uses_safe_subprocess_settings(monkeypatch):
    seen = {}

    def fake(argv, **kw):
        seen.update(kw, argv=argv)
        return type("CP", (), {"returncode": 0, "stdout": "/x\n", "stderr": ""})()

    monkeypatch.setattr(commands, "which", lambda t: "/opt/bin/go")
    monkeypatch.setattr(commands.subprocess, "run", fake)
    assert commands.tool_cache_dir("gocache") == "/x"
    assert seen["shell"] is False and seen["timeout"] == 5 and seen["input"] == ""
    assert seen["env"]["LANG"] == "C" and seen["argv"] == ["/opt/bin/go", "env", "GOCACHE"]


def test_docker_builder_old_argv(monkeypatch):
    monkeypatch.setattr(commands, "docker_accessible", lambda: True)
    monkeypatch.setattr(commands, "which", lambda t: f"/usr/bin/{t}")
    assert commands.resolve("docker.builder_old") == [
        "/usr/bin/docker",
        "builder",
        "prune",
        "-f",
        "--filter",
        "until=168h",
    ]
    monkeypatch.setattr(commands, "docker_accessible", lambda: False)
    assert commands.resolve("docker.builder_old") is None


def test_hf_prune_is_non_interactive_and_static(monkeypatch):
    monkeypatch.setattr(commands, "which", lambda t: f"/usr/bin/{t}")
    monkeypatch.setattr(commands, "hf_version", lambda: (1, 2, 0))
    assert commands.resolve("hf.prune") == ["/usr/bin/hf", "cache", "prune", "-y"]


def test_no_interactive_or_dynamic_commands_allow_listed():
    for cid, spec in commands.COMMANDS.items():
        assert "huggingface-cli" not in spec.tools, cid
        assert "delete-cache" not in spec.args, cid
        if spec.entry_re:
            # per-entry commands: the only template token is {entry}
            assert all(
                isinstance(a, str) and a and "$" not in a and "{" not in a.replace("{entry}", "")
                for a in (*spec.tools, *spec.args)
            ), cid
            continue
        assert not {"delete-cache", "rm"} & set(spec.args), cid
        # fmt: off
        assert all(isinstance(a, str) and a and "{" not in a and "$" not in a
                   for a in (*spec.tools, *spec.args)), cid
        # fmt: on


def test_per_entry_commands_are_validated(monkeypatch):
    monkeypatch.setattr(commands, "which", lambda t: f"/usr/bin/{t}")
    for cid, spec in commands.COMMANDS.items():
        if spec.entry_re:
            assert [a for a in spec.args if "{" in a] and all(
                a.replace("{entry}", "").count("{") == 0 for a in spec.args
            ), cid
            assert spec.entry_kind in ("name", "path")
    assert commands.resolve("ollama.rm", "llama3.2:3b") == ["/usr/bin/ollama", "rm", "llama3.2:3b"]
    for bad in ("-rf", "a b", "../x", "llama3"):
        with pytest.raises(ValueError):
            commands.resolve("ollama.rm", bad)
    with pytest.raises(ValueError):
        commands.resolve("ollama.rm")


@pytest.mark.parametrize("have,ok", [((1, 42), True), ((1, 41), False), (None, False)])
def test_docker_volumes_gate_fails_closed(monkeypatch, have, ok):
    monkeypatch.setattr(commands, "docker_accessible", lambda: True)
    monkeypatch.setattr(commands, "which", lambda t: f"/usr/bin/{t}")
    monkeypatch.setattr(commands, "docker_api_version", lambda: have)
    assert (commands.resolve("docker.volumes") is not None) is ok
    assert (commands.gate_failure("docker_api>=1.42") is None) is ok


# -- per-entry command run-time guards (temp HOME, tiny files, every tool mocked) -----------


def _entry_item(tmp_path, monkeypatch, cmd, rel, kind, ref, **kw):
    from headroom.domain import paths, planner
    from headroom.domain.models import CleanerDef, Entry, Option, ScanResult
    from headroom.infrastructure.deleter import Deleter

    home = tmp_path / "home"
    target = home / rel
    if kind == "dir":
        target.mkdir(parents=True)
    else:
        target.parent.mkdir(parents=True)
        target.write_text("x")
    monkeypatch.setenv("HOME", str(home))
    policy = paths.SafetyPolicy(home=str(home))
    root = policy.root_for(str(target))
    entry = Entry(
        path=str(target),
        root=root,
        kind=kind,
        ref=ref,
        action=kw.pop("action", "command"),
        report_only=kw.pop("report_only", False),
        cwd=kw.pop("cwd", None),
    )
    opt = Option(
        id=cmd,
        label=cmd,
        description="",
        rating="caution",
        method="command",
        command=cmd,
        command_only=True,
        split=True,
    )
    r = ScanResult(
        key=cmd,
        option=opt,
        cleaner=CleanerDef("c", "C", "Developer Caches", [opt]),
        label=cmd,
        entries=[entry],
        commands=[["/usr/bin/x"]],
    )
    plan = planner.CleanPlan(
        items=[planner.PlanItem(result=r, entries=[entry], commands=[["/usr/bin/x"]], root_actions=[])], dry_run=False
    )
    calls = []

    def run_cmd(argv, **k):
        calls.append(argv)
        return commands.CommandResult(argv, 0, "", "")

    monkeypatch.setattr(commands, "which", lambda t: f"/usr/bin/{t}")
    return Deleter(policy, dry_run=False, run_command=run_cmd), plan, target, calls


OLLAMA = ".ollama/models/manifests/registry.ollama.ai/library/llama3/8b"


def test_tampered_action_delete_never_raw_deletes_per_entry_rows(tmp_path, monkeypatch):
    d, plan, target, calls = _entry_item(
        tmp_path, monkeypatch, "ollama.rm", OLLAMA, "file", "llama3:8b", action="delete"
    )
    d.run(plan)
    assert target.exists()
    assert calls == [["/usr/bin/ollama", "rm", "llama3:8b"]]  # only the command path ran


def test_report_only_entry_is_refused_on_every_path(tmp_path, monkeypatch):
    d, plan, target, calls = _entry_item(
        tmp_path, monkeypatch, "ollama.rm", OLLAMA, "file", "llama3:8b", report_only=True
    )
    assert d.run(plan).items[0].errors == 1 and not calls and target.exists()
    d, plan, target, calls = _entry_item(
        tmp_path / "b", monkeypatch, "ollama.rm", OLLAMA, "file", "llama3:8b", report_only=True, action="delete"
    )
    assert d.run(plan).items[0].errors == 1 and not calls and target.exists()
    # a plain (non per-entry) option's report-only entry is never deleted either
    d, plan, target, calls = _entry_item(
        tmp_path / "c", monkeypatch, "pip.purge", ".cache/pip/x", "file", None, report_only=True, action="delete"
    )
    assert d.run(plan).items[0].errors == 1 and target.exists()


def test_bazel_ref_must_be_the_entry_path(tmp_path, monkeypatch):
    base = ".cache/bazel/_bazel_u/" + "a" * 32
    ws = tmp_path / "ws"
    ws.mkdir()
    other = str(tmp_path / "home" / ".cache/bazel/_bazel_u" / ("b" * 32))
    d, plan, target, calls = _entry_item(tmp_path, monkeypatch, "bazel.expunge", base, "dir", other, cwd=str(ws))
    assert d.run(plan).items[0].errors == 1 and not calls
    d, plan, target, calls = _entry_item(tmp_path / "ok", monkeypatch, "bazel.expunge", base, "dir", None, cwd=str(ws))
    plan.items[0].entries[0].ref = str(target)
    assert d.run(plan).items[0].errors == 0 and len(calls) == 1


def test_swapped_ollama_or_rustup_ref_is_refused(tmp_path, monkeypatch):
    d, plan, target, calls = _entry_item(tmp_path, monkeypatch, "ollama.rm", OLLAMA, "file", "other:1b")
    assert d.run(plan).items[0].errors == 1 and not calls
    d, plan, target, calls = _entry_item(
        tmp_path / "r", monkeypatch, "rustup.uninstall", ".rustup/toolchains/beta", "dir", "stable"
    )
    assert d.run(plan).items[0].errors == 1 and not calls
