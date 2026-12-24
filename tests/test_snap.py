"""Snap packaging: install detection, the helper and data paths inside the snap, and the
snapcraft.yaml / launcher contract the code depends on."""

import os
import re
from pathlib import Path

import pytest

from headroom.infrastructure import packaging, privileged, registry

ROOT = Path(__file__).resolve().parent.parent
SNAP_PKG = "/snap/headroom/42/usr/lib/python3/dist-packages/headroom/infrastructure/packaging.py"
DEB_PKG = "/usr/lib/python3/dist-packages/headroom/infrastructure/packaging.py"


@pytest.mark.parametrize(
    "module_file,root",
    [
        (SNAP_PKG, "/snap/headroom/42"),
        ("/snap/headroom/x1/usr/lib/python3/dist-packages/headroom/infrastructure/packaging.py", "/snap/headroom/x1"),
        (DEB_PKG, None),
        ("/home/u/src/headroom/headroom/infrastructure/packaging.py", None),
        ("/snapshots/headroom/42/usr/lib/headroom/infrastructure/packaging.py", None),
        ("/snap/headroom", None),
        ("/snap/headroom/42", None),
    ],
)
def test_snap_root_comes_from_the_module_path(module_file, root):
    assert packaging.snap_root(module_file) == root
    assert packaging.in_snap(module_file) is (root is not None)


def test_snap_root_ignores_the_snap_environment_variable(monkeypatch):
    monkeypatch.setenv("SNAP", "/snap/headroom/42")
    assert packaging.snap_root(DEB_PKG) is None


def test_this_checkout_is_not_a_snap():
    assert packaging.in_snap() is False


@pytest.mark.parametrize("module_file,share", [(SNAP_PKG, "/snap/headroom/42/usr/share"), (DEB_PKG, "/usr/share")])
def test_share_dir_is_relative_to_the_install_prefix(module_file, share):
    assert packaging.share_dir(module_file) == share


def test_helper_path_is_the_deb_path_outside_a_snap(monkeypatch):
    monkeypatch.setattr(packaging, "snap_root", lambda module_file=None: None)
    assert privileged.helper_path() == privileged.HELPER_PATH == "/usr/libexec/headroom/headroom-helper"


def test_helper_path_is_inside_the_snap(monkeypatch):
    monkeypatch.setattr(packaging, "snap_root", lambda module_file=None: "/snap/headroom/42")
    assert privileged.helper_path() == "/snap/headroom/42/usr/libexec/headroom/headroom-helper"


def test_helper_installed_checks_the_resolved_path(monkeypatch, tmp_path):
    seen = []
    real_stat = os.stat

    def fake_stat(p, *a, **k):
        seen.append(p)
        return real_stat(p, *a, **k)

    monkeypatch.setattr(packaging, "snap_root", lambda module_file=None: str(tmp_path / "snaproot"))
    monkeypatch.setattr(privileged.os, "stat", fake_stat)
    assert privileged.helper_installed() is False  # missing, and never root-owned under tmp
    assert seen[0] == str(tmp_path / "snaproot" / privileged.SNAP_HELPER)


def test_helper_is_invoked_at_the_resolved_path(monkeypatch):
    calls = []
    monkeypatch.setattr(packaging, "snap_root", lambda module_file=None: "/snap/headroom/42")
    monkeypatch.setattr(privileged, "helper_installed", lambda path=None: True)
    monkeypatch.setattr(
        privileged.subprocess,
        "run",
        lambda argv, **kw: calls.append(argv) or privileged.subprocess.CompletedProcess(argv, 0, "", ""),
    )
    privileged.run_plan([{"id": "apt.clean"}])
    assert calls[0][:2] == ["/usr/bin/pkexec", "/snap/headroom/42/usr/libexec/headroom/headroom-helper"]


def test_default_data_dir_finds_the_installed_cleaners(monkeypatch):
    want = "/snap/headroom/42/usr/share/headroom/cleaners"
    monkeypatch.setattr(packaging, "share_dir", lambda module_file=None: "/snap/headroom/42/usr/share")
    monkeypatch.setattr(registry.os.path, "isdir", lambda p: p == want)
    assert registry.default_data_dir() == want


# ------------------------------------------------------------ snapcraft.yaml contract
SNAPCRAFT = (ROOT / "snap" / "snapcraft.yaml").read_text()
LAUNCHER = (ROOT / "snap" / "local" / "headroom-launcher").read_text()


def _organize(src):
    m = re.search(rf"^\s+{re.escape(src)}: (\S+)$", SNAPCRAFT, re.M)
    assert m, src
    return m.group(1)


def test_snapcraft_is_classic_on_core22():
    assert re.search(r"^confinement: classic$", SNAPCRAFT, re.M)
    assert re.search(r"^base: core22$", SNAPCRAFT, re.M)
    assert re.search(r"^name: headroom$", SNAPCRAFT, re.M)


def test_snapcraft_layout_matches_the_code():
    assert _organize("helper/headroom-helper") == privileged.SNAP_HELPER
    assert _organize("headroom") == "usr/lib/python3/dist-packages/headroom"
    assert _organize("data/cleaners") == "usr/share/headroom/cleaners"
    assert _organize("snap/local/headroom-launcher") == "usr/bin/headroom-launcher"
    assert re.search(r"^    command: usr/bin/headroom-launcher$", SNAPCRAFT, re.M)
    # the package path must be <prefix>/lib/python3/dist-packages/headroom for share_dir()
    pkg_file = "/snap/headroom/1/" + _organize("headroom") + "/infrastructure/packaging.py"
    assert packaging.share_dir(pkg_file) == "/snap/headroom/1/usr/share"


def test_snapcraft_version_comes_from_the_package():
    assert "headroom/__init__.py" in SNAPCRAFT and "craftctl set version" in SNAPCRAFT


def test_snapcraft_stages_the_tested_toolkit_stack():
    for pkg in ("python3-gi", "gir1.2-gtk-4.0", "gir1.2-adw-1", "libadwaita-1-0"):
        assert re.search(rf"^      - {re.escape(pkg)}$", SNAPCRAFT, re.M), pkg
    # python3.10 is in the core22 base, so snapcraft would drop it anyway: the launcher uses core22's
    assert not re.search(r"^      - python3(\.10)?$", SNAPCRAFT, re.M)
    assert "enable-patchelf" in SNAPCRAFT
    # snapcraft skips patchelf for any part that overrides prime
    assert not re.search(r"^    override-prime:", SNAPCRAFT, re.M)


def test_launcher_runs_core22_python_through_core22_loader_isolated():
    assert LAUNCHER.startswith("#!/bin/sh\n")
    assert "base=/snap/core22/current\n" in LAUNCHER
    assert 'exec "$base/lib64/ld-linux-x86-64.so.2" --library-path "$base/lib/$arch:$base/usr/lib/$arch"' in LAUNCHER
    assert '"$base/usr/bin/python3.10" -I -c' in LAUNCHER
    assert 'runpy.run_module("headroom", run_name="__main__", alter_sys=True)' in LAUNCHER
    assert '"$SNAP/usr/lib/python3/dist-packages" "$@"' in LAUNCHER
    exported = re.findall(r"^export (\w+)=", LAUNCHER, re.M)
    assert exported and not {"LD_LIBRARY_PATH", "PYTHONPATH", "PYTHONHOME", "LD_PRELOAD"} & set(exported)
    assert os.access(ROOT / "snap" / "local" / "headroom-launcher", os.X_OK)


def test_helper_keeps_the_host_python_shebang():
    # pkexec runs the helper as root with the host's python3, never the snap's
    first = (ROOT / "helper" / "headroom-helper").read_text().splitlines()[0]
    assert first == "#!/usr/bin/python3 -I"


# ------------------------------------------------------------- host environment restore
def test_host_env_changes_is_empty_outside_a_snap():
    env = {"HEADROOM_HOST_XDG_DATA_DIRS": "/usr/share", "XDG_DATA_DIRS": "/snap/x/usr/share:/usr/share"}
    assert packaging.host_env_changes(env, DEB_PKG) == {}


def test_host_env_changes_restores_saved_values_and_unsets_the_rest():
    env = {
        "XDG_DATA_DIRS": "/snap/headroom/42/usr/share:/usr/share",
        "HEADROOM_HOST_XDG_DATA_DIRS": "/usr/local/share:/usr/share",
        "GI_TYPELIB_PATH": "/snap/headroom/42/usr/lib/x86_64-linux-gnu/girepository-1.0",
        "HEADROOM_HOST_GI_TYPELIB_PATH": packaging.UNSET,
        "HEADROOM_HOST_GIO_MODULE_DIR": packaging.UNSET,
    }
    assert packaging.host_env_changes(env, SNAP_PKG) == {
        "XDG_DATA_DIRS": "/usr/local/share:/usr/share",
        "GI_TYPELIB_PATH": None,
        "GIO_MODULE_DIR": None,
        "HEADROOM_HOST_XDG_DATA_DIRS": None,
        "HEADROOM_HOST_GI_TYPELIB_PATH": None,
        "HEADROOM_HOST_GIO_MODULE_DIR": None,
    }


def test_launcher_saves_every_variable_the_code_restores():
    m = re.search(r"^for name in (.+); do$", LAUNCHER, re.M)
    assert m and tuple(m.group(1).split()) == packaging.SNAP_ENV
    assert set(re.findall(r"^export (\w+)=", LAUNCHER, re.M)) == set(packaging.SNAP_ENV)
    assert f"${{$name-{packaging.UNSET}}}" in LAUNCHER and f'"{packaging.HOST_PREFIX}$name=$value"' in LAUNCHER


def test_gui_launches_go_through_the_env_restoring_helper():
    gtk = ROOT / "headroom" / "interfaces" / "gtk"
    for f in gtk.glob("*.py"):
        if f.name == "launch.py":
            continue
        text = f.read_text()
        for call in ("Gio.Subprocess.new", "launch_default_for_uri", "Gtk.show_uri", "spawn_async", "GLib.spawn"):
            assert call not in text, f"{f.name} launches a host program with {call}; use launch.py"


# ------------------------------------------------------------- snapcraft build steps
def _scriptlet(name, part="headroom"):
    body = re.search(rf"^  {part}:\n((?:    .*\n|      .*\n|\n)+?)(?=^  \S|\Z)", SNAPCRAFT, re.M)
    assert body, part
    m = re.search(rf"^    {name}: \|\n((?:      .*\n|\n)+)", body.group(1), re.M)
    assert m, (part, name)
    return m.group(1)


def test_override_build_uses_pre_organize_paths():
    # organize runs after override-build: organized (usr/...) paths do not exist yet there
    script = _scriptlet("override-build")
    assert "$CRAFT_PART_INSTALL/usr/" not in script
    assert "$CRAFT_PART_INSTALL/data/io.github.kdcllc.Headroom.desktop" in script
    assert "$CRAFT_PART_INSTALL/helper/headroom-helper" in script


def test_runtime_build_makes_an_svg_capable_loader_cache_for_this_snap():
    script = _scriptlet("override-build", part="runtime")
    assert 'cd "$CRAFT_PART_INSTALL"' in script
    assert "/usr/lib/x86_64-linux-gnu/gdk-pixbuf-2.0/gdk-pixbuf-query-loaders" in script
    assert "/snap/$CRAFT_PROJECT_NAME/current/" in script and "/snap/headroom/" not in script
    assert "grep -q 'svg'" in script and "|| true" not in script
    for pkg in ("libglib2.0-bin", "libgdk-pixbuf-2.0-0", "librsvg2-common", "shared-mime-info"):
        assert re.search(rf"^      - {re.escape(pkg)}\s", SNAPCRAFT, re.M), pkg


def test_workflows_take_the_snap_name_from_snapcraft_yaml():
    for name in ("snap.yml", "snap-promote.yml"):
        text = (WORKFLOWS / name).read_text()
        assert "sed -n 's/^name: //p' snap/snapcraft.yaml" in text, name
        assert "/snap/headroom" not in text and "snapcraft release headroom" not in text, name


# ------------------------------------------------------------- store credentials split
WORKFLOWS = ROOT / ".github" / "workflows"


def test_edge_publishing_uses_only_the_edge_login():
    for name in ("snap.yml", "release.yml"):
        text = (WORKFLOWS / name).read_text()
        assert "SNAPCRAFT_STORE_CREDENTIALS_STABLE" not in text, name
        assert re.findall(r"secrets\.(SNAPCRAFT_\w+)", text) and set(re.findall(r"secrets\.(SNAPCRAFT_\w+)", text)) == {
            "SNAPCRAFT_STORE_CREDENTIALS_EDGE"
        }, name
    snap = (WORKFLOWS / "snap.yml").read_text()
    assert re.search(r"^          release: edge$", snap, re.M)
    assert "stable" not in re.sub(r"#.*", "", snap)


def test_stable_promotion_is_manual_protected_and_uses_only_the_stable_login():
    text = (WORKFLOWS / "snap-promote.yml").read_text()
    on = re.search(r"^on:\n((?:  .*\n)+)", text, re.M).group(1)
    assert re.findall(r"^  (\w+):", on, re.M) == ["workflow_dispatch"]
    assert re.search(r"^    environment: snap-stable$", text, re.M)
    assert set(re.findall(r"secrets\.(SNAPCRAFT_\w+)", text)) == {"SNAPCRAFT_STORE_CREDENTIALS_STABLE"}
    assert "grep -Eqx '[0-9]+'" in text  # the revision input is digits only


def test_share_dir_resolves_the_current_symlink_like_snap_root(tmp_path):
    rev = tmp_path / "snap" / "x1"
    pkg = rev / "usr" / "lib" / "python3" / "dist-packages" / "headroom" / "infrastructure"
    pkg.mkdir(parents=True)
    (tmp_path / "snap" / "current").symlink_to("x1")
    via_current = str(tmp_path / "snap" / "current" / "usr/lib/python3/dist-packages/headroom/infrastructure/packaging.py")
    assert packaging.share_dir(via_current) == str(rev / "usr" / "share")
