"""Host programs started from the GUI get the host environment back (snap launcher vars)."""

import pytest

pytest.importorskip("gi")

from headroom.infrastructure import packaging  # noqa: E402
from headroom.interfaces.gtk import launch  # noqa: E402

CHANGES = {"XDG_DATA_DIRS": "/usr/local/share:/usr/share", "GI_TYPELIB_PATH": None, "HEADROOM_HOST_XDG_DATA_DIRS": None}


@pytest.fixture
def snap_env(monkeypatch):
    monkeypatch.setenv("GI_TYPELIB_PATH", "/snap/headroom/42/usr/lib/x86_64-linux-gnu/girepository-1.0")
    monkeypatch.setenv("XDG_DATA_DIRS", "/snap/headroom/42/usr/share:/usr/share")
    monkeypatch.setenv("HEADROOM_HOST_XDG_DATA_DIRS", "/usr/local/share:/usr/share")
    monkeypatch.setattr(packaging, "host_env_changes", lambda *a, **k: dict(CHANGES))


def test_spawn_restores_the_host_environment(snap_env, tmp_path):
    out = tmp_path / "env.txt"
    proc = launch.spawn(["/bin/sh", "-c", f'env > "{out}"'])
    assert proc.wait_check()
    env = dict(line.split("=", 1) for line in out.read_text().splitlines() if "=" in line)
    assert env["XDG_DATA_DIRS"] == "/usr/local/share:/usr/share"
    assert "GI_TYPELIB_PATH" not in env and "HEADROOM_HOST_XDG_DATA_DIRS" not in env


def test_launch_context_restores_the_host_environment(snap_env, app):
    ctx = launch.launch_context(app.window)
    env = dict(e.split("=", 1) for e in ctx.get_environment())
    assert env["XDG_DATA_DIRS"] == "/usr/local/share:/usr/share"
    assert "GI_TYPELIB_PATH" not in env and "HEADROOM_HOST_XDG_DATA_DIRS" not in env
