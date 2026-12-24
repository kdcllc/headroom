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
