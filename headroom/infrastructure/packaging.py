"""How this copy of Headroom was installed (.deb, snap or a source checkout).

The snap root is derived from where this module lives on disk, never from ``$SNAP``:
environment variables are user-controlled, and the helper path built from this root
is what pkexec runs as root.
"""

from __future__ import annotations

import os

SNAP_MOUNT = "/snap"


def snap_root(module_file: str = __file__) -> str | None:
    """``/snap/<name>/<revision>`` when running from an installed snap, else None."""
    parts = os.path.realpath(module_file).split(os.sep)  # ['', 'snap', name, revision, ...]
    if len(parts) > 4 and os.sep + parts[1] == SNAP_MOUNT and parts[2] and parts[3]:
        return os.sep.join(parts[:4])
    return None


def in_snap(module_file: str = __file__) -> bool:
    return snap_root(module_file) is not None


def share_dir(module_file: str = __file__) -> str:
    """``<prefix>/share`` for the prefix this package is installed under.

    The package lives in ``<prefix>/lib/python3/dist-packages/headroom``: ``/usr`` for the
    .deb, ``/snap/headroom/<rev>/usr`` for the snap.
    """
    # realpath, like snap_root(): /snap/<name>/current resolves to the running revision
    pkg = os.path.dirname(os.path.dirname(os.path.realpath(module_file)))  # .../headroom
    return os.path.normpath(os.path.join(pkg, "..", "..", "..", "..", "share"))


# Variables the snap launcher (snap/local/headroom-launcher) points at the snap's own toolkit
# stack. It saves the host's value of each as HEADROOM_HOST_<NAME> (UNSET when it had none), so
# host programs Headroom opens (a browser, the file manager, Disk Usage Analyzer) get them back.
SNAP_ENV = ("GI_TYPELIB_PATH", "GSETTINGS_SCHEMA_DIR", "GDK_PIXBUF_MODULE_FILE", "GIO_MODULE_DIR", "XDG_DATA_DIRS")
HOST_PREFIX = "HEADROOM_HOST_"
UNSET = "__unset__"


def host_env_changes(environ: dict[str, str] | None = None, module_file: str = __file__) -> dict[str, str | None]:
    """Changes that give a host program the host's environment: name -> value, or None to unset.

    Empty outside a snap. The ``HEADROOM_HOST_*`` bookkeeping variables are always removed.
    """
    if not in_snap(module_file):
        return {}
    env = os.environ if environ is None else environ
    changes: dict[str, str | None] = {}
    for name in SNAP_ENV:
        saved = env.get(HOST_PREFIX + name)
        if saved is not None:
            changes[name] = None if saved == UNSET else saved
    for name in env:
        if name.startswith(HOST_PREFIX):
            changes[name] = None
    return changes
