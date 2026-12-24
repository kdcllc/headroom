"""Parsers for the text output of system tools (always run with LANG=C)."""

from __future__ import annotations

import json
import re
from typing import Any, cast

_DEC_UNITS = {"b": 1, "kb": 1000, "mb": 1000**2, "gb": 1000**3, "tb": 1000**4, "pb": 1000**5}
_BIN_UNITS = {"b": 1, "k": 1024, "m": 1024**2, "g": 1024**3, "t": 1024**4, "p": 1024**5}


def parse_docker_size(text: str) -> int:
    """``14.68GB (86%)`` -> bytes (docker uses decimal SI units)."""
    m = re.match(r"\s*([\d.]+)\s*([kKMGTP]?B)", text or "")
    if not m:
        return 0
    return int(float(m.group(1)) * _DEC_UNITS[m.group(2).lower()])


def parse_docker_df(output: str) -> dict[str, dict[str, int]]:
    """``docker system df --format '{{json .}}'`` -> {Type: {size, reclaimable, count, active}}."""
    out: dict[str, dict[str, int]] = {}
    for line in output.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        kind = row.get("Type")
        if not kind:
            continue
        out[kind] = {
            "size": parse_docker_size(row.get("Size", "")),
            "reclaimable": parse_docker_size(row.get("Reclaimable", "")),
            "count": int(row.get("TotalCount") or 0),
            "active": int(row.get("Active") or 0),
        }
    return out


def parse_journal_usage(output: str) -> int:
    """``Archived and active journals take up 4.0G in the file system.`` -> bytes."""
    m = re.search(r"take up\s+([\d.]+)\s*([BKMGTP])", output or "")
    if not m:
        return 0
    return int(float(m.group(1)) * _BIN_UNITS[m.group(2).lower()])


def parse_snap_list(output: str) -> list[dict[str, str]]:
    """``snap list --all --color=never --unicode=never`` -> rows."""
    rows: list[dict[str, str]] = []
    lines = (output or "").splitlines()
    for line in lines[1:] if lines and lines[0].startswith("Name") else lines:
        f = line.split()
        if len(f) < 6:
            continue
        rows.append({"name": f[0], "version": f[1], "rev": f[2], "tracking": f[3], "publisher": f[4], "notes": f[-1]})
    return rows


def disabled_snaps(output: str) -> list[tuple[str, str]]:
    """(name, revision) pairs whose Notes column contains ``disabled``."""
    out: list[tuple[str, str]] = []
    for row in parse_snap_list(output):
        notes = row["notes"].split(",")
        if "disabled" in notes and row["rev"].isdigit():
            out.append((row["name"], row["rev"]))
    return out


def parse_apt_simulation(output: str) -> list[str]:
    """Package names from ``apt-get -s autoremove --purge`` (``Remv``/``Purg`` lines)."""
    pkgs: list[str] = []
    for line in (output or "").splitlines():
        m = re.match(r"^(Remv|Purg)\s+(\S+)", line)
        if m:
            name = m.group(2)
            if name not in pkgs:
                pkgs.append(name)
    return pkgs


def running_kernel_packages(uname_r: str) -> set[str]:
    return {
        f"{p}-{uname_r}"
        for p in (
            "linux-image",
            "linux-image-unsigned",
            "linux-modules",
            "linux-modules-extra",
            "linux-headers",
            "linux-objects-nvidia",
            "linux-signatures-nvidia",
        )
    }


def parse_installed_sizes(output: str) -> int:
    """Sum of ``dpkg-query -W -f='${Installed-Size}\\n'`` (KiB) -> bytes."""
    total = 0
    for line in (output or "").split():
        if line.isdigit():
            total += int(line) * 1024
    return total


def parse_glib_size(text: str) -> int:
    """``553.7 MB`` / ``1.0 GB`` / ``12 bytes`` (GLib decimal units) -> bytes."""
    m = re.match(r"\s*([\d.,]+)\s*(bytes|[kKMGTP]?B)\b", text or "")
    if not m:
        return 0
    num = float(m.group(1).replace(",", "."))
    unit = m.group(2)
    if unit == "bytes":
        return int(num)
    return int(num * _DEC_UNITS[unit.lower()])


def parse_flatpak_runtimes(output: str) -> list[tuple[str, str, int]]:
    """``flatpak list --runtime --columns=application,branch,size`` -> (id, branch, bytes)."""
    rows: list[tuple[str, str, int]] = []
    for line in (output or "").splitlines():
        f = [c.strip() for c in line.split("\t")]
        if len(f) < 3 or f[0].lower() in ("application id", "application"):
            continue
        rows.append((f[0], f[1], parse_glib_size(f[2])))
    return rows


def parse_flatpak_app_runtimes(output: str) -> set[tuple[str, str]]:
    """``flatpak list --app --columns=runtime`` -> {(runtime id, branch)}."""
    used: set[tuple[str, str]] = set()
    for line in (output or "").splitlines():
        ref = line.strip()
        parts = ref.split("/")
        if len(parts) == 3:
            used.add((parts[0], parts[2]))
    return used


def estimate_unused_flatpak(runtimes_out: str, apps_out: str) -> tuple[int, list[str]]:
    """Best-effort size of runtimes no app depends on (approximate)."""
    used = parse_flatpak_app_runtimes(apps_out)
    used_ids = {u[0] for u in used}
    total = 0
    names: list[str] = []
    for rid, branch, size in parse_flatpak_runtimes(runtimes_out):
        if (rid, branch) in used:
            continue
        # extensions of a used runtime (…Platform.Locale, …Platform.GL.default) stay
        if any(rid.startswith(u + ".") for u in used_ids):
            continue
        total += size
        names.append(f"{rid}//{branch}")
    return total, names


def parse_snap_retain(output: str) -> int | None:
    """``snap get system refresh.retain`` -> the number of kept revisions (2-20)."""
    text = (output or "").strip()
    return int(text) if text.isascii() and text.isdigit() and 2 <= int(text) <= 20 else None


_TS_UNITS = {
    "b": 1,
    "kb": 1000,
    "mb": 1000**2,
    "gb": 1000**3,
    "tb": 1000**4,
    "kib": 1024,
    "mib": 1024**2,
    "gib": 1024**3,
    "tib": 1024**4,
}


def parse_timeshift_list(output: str) -> dict[str, int | str | None] | None:
    """``timeshift --list`` -> {snapshots, device, free_bytes}, or None if unparseable.

    Mirrors the helper's in-root parser. ``free_bytes`` is None when the output
    states no free space (e.g. no snapshots). Snapshot sizes are never printed.
    """
    text = output or ""
    dev = re.search(r"^Device\s*:\s*(\S[^\n]*?)\s*$", text, re.M)
    if not dev or dev.group(1) == "Not Selected" or len(dev.group(1)) > 120:
        return None
    rows = re.findall(r"^\d+\s+>\s", text, re.M)
    m = re.search(r"^(\d+) snapshots?, (\d+(?:\.\d+)?)\s*([KMGT]i?B|B) free\s*$", text, re.M)
    if m:
        count: int = int(m.group(1))
        free: int | None = int(float(m.group(2)) * _TS_UNITS[m.group(3).lower()])
    elif rows or "No snapshots" in text:
        count, free = len(rows), None
    else:
        return None
    return {"snapshots": count, "device": dev.group(1), "free_bytes": free}


# --------------------------------------------------------------------------
# version gates, rustup, ollama, bazel
# --------------------------------------------------------------------------


def parse_docker_api_version(text: str) -> tuple[int, int] | None:
    """``docker version --format '{{.Server.APIVersion}}'`` -> ``(1, 43)``."""
    m = re.fullmatch(r"\s*(\d+)\.(\d+)\s*", text or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def parse_hf_version(text: str) -> tuple[int, ...] | None:
    """``huggingface_hub version: 1.2.0`` or ``1.2.0`` -> ``(1, 2, 0)``."""
    m = re.search(r"\d+(?:\.\d+)+", text or "")
    return tuple(int(x) for x in m.group(0).split(".")) if m else None


_TOML_HEADER = re.compile(r"^\s*\[")
_TOML_STR = r"""(?:"([^"]*)"|'([^']*)')"""


def parse_rustup_default(settings_toml: str) -> str | None:
    """``default_toolchain = "stable-x86_64-..."`` (top-level key) -> the toolchain name."""
    for line in (settings_toml or "").splitlines():
        if _TOML_HEADER.match(line):
            break
        m = re.match(r"^\s*default_toolchain\s*=\s*" + _TOML_STR, line)
        if m:
            return m.group(1) or m.group(2) or None
    return None


def parse_rustup_pinned(settings_toml: str) -> set[str]:
    """Toolchain values of the ``[overrides]`` table (directory pins)."""
    out: set[str] = set()
    inside = False
    for line in (settings_toml or "").splitlines():
        if _TOML_HEADER.match(line):
            inside = line.strip() == "[overrides]"
            continue
        if not inside:
            continue
        m = re.match(r"^\s*(?:\"[^\"]*\"|'[^']*'|[^=\s]+)\s*=\s*" + _TOML_STR, line)
        if m and (m.group(1) or m.group(2)):
            out.add(m.group(1) or m.group(2))
    return out


def ollama_manifest_digests(manifest_json: str) -> list[str]:
    """Config and layer ``digest`` values (``sha256:...``) of an Ollama manifest; ``[]`` if bad."""
    try:
        data: Any = json.loads(manifest_json)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    doc = cast("dict[str, Any]", data)
    layers = cast("list[Any]", doc.get("layers")) if isinstance(doc.get("layers"), list) else []
    items: list[Any] = [doc.get("config"), *layers]
    out: list[str] = []
    for item in items:
        digest = cast("dict[str, Any]", item).get("digest") if isinstance(item, dict) else None
        if isinstance(digest, str) and digest not in out:
            out.append(digest)
    return out


def bazel_workspace_of(do_not_build_here: str) -> str | None:
    """The workspace path in an output base's ``DO_NOT_BUILD_HERE`` file."""
    for line in (do_not_build_here or "").splitlines():
        line = line.strip()
        if line:
            return line if line.startswith("/") else None
    return None
