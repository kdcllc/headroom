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


@pytest.mark.parametrize("kind,tool,args", [
    ("gocache", "go", ["env", "GOCACHE"]),
    ("gomodcache", "go", ["env", "GOMODCACHE"]),
    ("yarn_cache", "yarn", ["cache", "dir"]),
])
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


@pytest.mark.parametrize("result", [
    commands.CommandResult(["x"], 1, "/p\n", "boom"),
    commands.CommandResult(["x"], -1, "/p\n", "timed out", timed_out=True),
    commands.CommandResult(["x"], 0, "", ""),
    commands.CommandResult(["x"], 0, "  \n", ""),
    commands.CommandResult(["x"], 0, "relative/dir\n", ""),
])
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
        "/usr/bin/docker", "builder", "prune", "-f", "--filter", "until=168h"]
    monkeypatch.setattr(commands, "docker_accessible", lambda: False)
    assert commands.resolve("docker.builder_old") is None


def test_hf_prune_is_non_interactive_and_static(monkeypatch):
    monkeypatch.setattr(commands, "which", lambda t: f"/usr/bin/{t}")
    assert commands.resolve("hf.prune") == ["/usr/bin/hf", "cache", "prune", "-y"]


def test_no_interactive_or_dynamic_commands_allow_listed():
    for cid, spec in commands.COMMANDS.items():
        assert "huggingface-cli" not in spec.tools, cid
        assert not {"delete-cache", "rm"} & set(spec.args), cid
        assert all(isinstance(a, str) and a and "{" not in a and "$" not in a
                   for a in (*spec.tools, *spec.args)), cid
