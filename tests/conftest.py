"""Shared fixtures: an isolated fake $HOME for every test."""

import importlib.machinery
import importlib.util
import os
import sys
from typing import Any

import pytest

os.environ.setdefault("HEADROOM_UPDATE_CHECK", "0")  # no test ever reaches the network

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

FIXTURES = os.path.join(ROOT, "tests", "fixtures")
HELPER = os.path.join(ROOT, "helper", "headroom-helper")
_REAL_LOOKUP: list = []  # the unpatched commands.tool_cache_dir, for opt-outs


@pytest.fixture(scope="session", autouse=True)
def _no_host_tool_lookup():
    """Host independence: the registry asks ``go env`` / ``yarn cache dir`` where caches live.

    Session-scoped so the module-scoped UI ``app`` fixture is covered too.
    """
    from headroom.infrastructure import commands

    real = commands.tool_cache_dir
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(commands, "tool_cache_dir", lambda kind: None)
        _REAL_LOOKUP.append(real)
        yield


# SafetyPolicy never lists the real /media/<user> mounts. Patched at import time because some test
# modules build a policy at collection time (before any fixture runs); a test may monkeypatch it again.
from headroom.domain.paths import SafetyPolicy  # noqa: E402

SafetyPolicy._removable_trash_roots = lambda self: []  # type: ignore[method-assign]


@pytest.fixture(autouse=True)
def _probe_paths_stay_in_tmp(tmp_path_factory, monkeypatch):
    """No test reads, stats or sizes a real ``probe_paths`` entry (e.g. /usr/share/ollama).

    Any probe path outside pytest's base temp dir is redirected to a nonexistent path inside it.
    """
    import dataclasses

    from headroom.infrastructure import scanner

    base = os.path.normpath(str(tmp_path_factory.getbasetemp().resolve()))
    real = scanner._size_probe

    def inside(p):
        return os.path.normpath(p).startswith(base + os.sep)

    def guarded(result, option, ctx):
        if option.probe_paths and not all(inside(p) for p in option.probe_paths):
            safe = [p if inside(p) else os.path.join(base, "_no_real_probe_path") for p in option.probe_paths]
            option = dataclasses.replace(option, probe_paths=safe)
        return real(result, option, ctx)

    monkeypatch.setattr(scanner, "_size_probe", guarded)


_GUARDED_TOOLS = frozenset(
    {
        "docker",
        "podman",
        "hf",
        "huggingface-cli",
        "ollama",
        "rustup",
        "bazel",
        "bazelisk",
        "conan",
        "ccache",
        "sccache",
        "deno",
        "bun",
        "mise",
        "pre-commit",
    }  # fmt: skip
)


@pytest.fixture(autouse=True)
def _no_real_cleaning_tools(request, monkeypatch):
    """No test executes a real external cleaning/inspection tool through ``commands.run``.

    A guarded argv returns a failed CommandResult without running; tests that patch
    ``commands.run`` themselves override this. tests/test_commands.py tests ``run`` itself.
    """
    if request.node.fspath.basename == "test_commands.py":
        return
    from headroom.infrastructure import commands

    real = commands.run

    def guarded(argv, *args, **kwargs):
        if isinstance(argv, list) and argv and isinstance(argv[0], str) and os.path.basename(argv[0]) in _GUARDED_TOOLS:
            return commands.CommandResult(argv, -1, "", "blocked: real tool run in tests")
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(commands, "run", guarded)


@pytest.fixture
def real_tool_cache_dir():
    """Opt out of the host-independence guard (request this fixture to call the real lookup)."""


@pytest.fixture(autouse=True)
def _tool_lookup_opt_out(request, monkeypatch):
    # tests/test_commands.py tests commands.tool_cache_dir itself (task 10): never guard those
    if request.node.fspath.basename == "test_commands.py" or "real_tool_cache_dir" in request.fixturenames:
        from headroom.infrastructure import commands

        monkeypatch.setattr(commands, "tool_cache_dir", _REAL_LOOKUP[0])


@pytest.fixture
def home(tmp_path, monkeypatch):
    h = tmp_path / "home" / "user"
    h.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USER", "user")
    for var in (
        "XDG_CONFIG_HOME",
        "XDG_CACHE_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
        "HF_HOME",
        "HF_HUB_CACHE",
        "GOPATH",
        "GOCACHE",
        "GOMODCACHE",
    ):
        monkeypatch.delenv(var, raising=False)
    return h


@pytest.fixture
def policy(home):
    from headroom.domain.paths import SafetyPolicy

    return SafetyPolicy()


def fixture_text(name):
    with open(os.path.join(FIXTURES, name), encoding="utf-8") as fh:
        return fh.read()


def write(path, data=b"x" * 10, mtime=None):
    path = str(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path


def snapshot(root):
    """{relpath: (type, size, link target)} for every entry below root."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        for name in dirnames + filenames:
            p = os.path.join(dirpath, name)
            st = os.lstat(p)
            link = os.readlink(p) if os.path.islink(p) else None
            out[os.path.relpath(p, root)] = (st.st_mode, st.st_size, link, st.st_mtime)
    return out


@pytest.fixture(scope="session")
def app(tmp_path_factory):
    """The one GTK application of the UI session (an application id registers once per process)."""
    from tests.ui.harness import make_app, pump, seed_home

    mp = pytest.MonkeyPatch()
    home = tmp_path_factory.mktemp("home")
    mp.setenv("HOME", str(home))
    for v in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
        mp.delenv(v, raising=False)
    from headroom.infrastructure import commands

    # keep the test inside the fake HOME: no docker/journal/snap probes, no tool commands
    mp.setattr(commands, "probe", lambda *a, **k: commands.Probe(None))
    mp.setattr(commands, "docker_accessible", lambda: False)
    mp.setattr(commands, "which", lambda tool: None)
    seed_home(str(home))
    from headroom.infrastructure.config import Config

    cfg = Config.load()
    a = make_app(cfg)
    a.home = str(home)
    yield a
    assert a.window is not None
    a.window.shutdown()
    a.window.destroy()
    pump(0.2)
    mp.undo()


def load_helper():
    """A fresh import of the root helper script (never executed as root by the tests)."""
    loader = importlib.machinery.SourceFileLoader("jc_helper", HELPER)
    spec = importlib.util.spec_from_loader("jc_helper", loader)
    assert spec is not None
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


@pytest.fixture
def raw_helper():
    """The helper with its real ``run()``; tests mock ``subprocess.run`` themselves."""
    return load_helper()


@pytest.fixture
def helper(monkeypatch):
    """The helper with ``run()`` replaced by a recorder (``helper.calls``) that succeeds."""
    mod: Any = load_helper()  # Any: the recorder is attached as a plain attribute
    calls = []

    def fake_run(argv, timeout=1800, extra_env=None):
        calls.append(argv)
        return 0, "", ""

    monkeypatch.setattr(mod, "run", fake_run)
    mod.calls = calls
    return mod
