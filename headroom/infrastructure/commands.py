"""Fixed allow-list of unprivileged tool commands and size probes.

Every subprocess runs with an argv list, ``shell=False``, a timeout and
``LANG=C``. Command ids come from cleaner definitions; anything not in
:data:`COMMANDS` is rejected at registry load.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass

from ..domain import parsers
from ..domain.command_specs import COMMANDS, CommandSpec, render_args
from ..i18n import N_, _

SAFE_ENV_KEYS = (
    "HOME",
    "USER",
    "LOGNAME",
    "PATH",
    "XDG_RUNTIME_DIR",
    "XDG_CACHE_HOME",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "HF_HOME",
    "HF_HUB_CACHE",
    "GOPATH",
    "GOCACHE",
    "GOMODCACHE",
    "CONDA_EXE",
    "NVM_DIR",
    "DOCKER_HOST",
)


def tool_env() -> dict[str, str]:
    env = {k: os.environ[k] for k in SAFE_ENV_KEYS if k in os.environ}
    env.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    extra = [os.path.expanduser(p) for p in ("~/.local/bin", "~/.cargo/bin", "~/go/bin")]
    env["PATH"] = ":".join([env["PATH"], *extra])
    env["LANG"] = "C"
    env["LC_ALL"] = "C"
    return env


def which(tool: str) -> str | None:
    if tool.startswith("~/") or tool.startswith("/"):
        path = os.path.expanduser(tool)
        return path if os.path.isfile(path) and os.access(path, os.X_OK) else None
    return shutil.which(tool, path=tool_env()["PATH"])


def docker_accessible() -> bool:
    """True if the user can talk to the Docker daemon without root."""
    if os.environ.get("DOCKER_HOST"):
        return which("docker") is not None
    sock = "/var/run/docker.sock"
    return which("docker") is not None and os.path.exists(sock) and os.access(sock, os.R_OK | os.W_OK)


def docker_api_version() -> tuple[int, int] | None:
    """Server API version of the Docker daemon the user can reach, or None (unknown)."""
    if not docker_accessible():
        return None
    r = run([which("docker") or "docker", "version", "--format", "{{.Server.APIVersion}}"], timeout=15)
    return parsers.parse_docker_api_version(r.stdout) if r.ok else None


def hf_version() -> tuple[int, ...] | None:
    """Installed ``hf`` CLI version, or None (unknown)."""
    path = which("hf")
    if not path:
        return None
    r = run([path, "version"], timeout=15)
    if not r.ok:
        r = run([path, "--version"], timeout=15)
    return parsers.parse_hf_version(r.stdout + r.stderr) if r.ok else None


_GATE_RE = re.compile(r"(\w+)>=(\d+(?:\.\d+)*)")
_GATE_REASONS = {
    "docker_api": N_("needs Docker Engine 23+ (API 1.42); older engines also delete named volumes"),
    "hf": N_("needs huggingface_hub 1.0+ (hf cache prune); older versions may delete more"),
}


def gate_failure(gate: str | None, cache: dict[str, str | None] | None = None) -> str | None:
    """None when *gate* passes, else the (translated) reason the option is unavailable.

    Fails closed: an unparsable gate, a missing tool or a version that cannot be read
    all count as failed. Results are stored in *cache* (one per scan) when given.
    """
    if not gate:
        return None
    if cache is not None and gate in cache:
        return cache[gate]
    m = _GATE_RE.fullmatch(gate)
    reason: str | None
    if m is None or m.group(1) not in _GATE_REASONS:
        reason = _("needs a version check that is not available ({gate})").format(gate=gate)
    else:
        need = tuple(int(x) for x in m.group(2).split("."))
        have = docker_api_version() if m.group(1) == "docker_api" else hf_version()
        ok = have is not None and have[: len(need)] >= need and len(have) >= len(need)
        reason = None if ok else _(_GATE_REASONS[m.group(1)])
    if cache is not None:
        cache[gate] = reason
    return reason


def resolve(
    command_id: str, entry: str | None = None, gate_cache: dict[str, str | None] | None = None
) -> list[str] | None:
    """Exact argv for an allow-listed command, or None if the tool is missing or a gate fails.

    *entry* is the validated per-entry argument (see ``render_args``; ``ValueError`` if bad).
    """
    spec = COMMANDS.get(command_id)
    if spec is None:
        raise KeyError(f"command not in allow-list: {command_id}")
    args = render_args(spec, entry)
    if gate_failure(spec.gate, gate_cache):
        return None
    if spec.needs_docker and not docker_accessible():
        return None
    for tool in (*spec.tools, *spec.extra_tools):
        path = which(tool)
        if path:
            return [path, *args]
    return None


def spec_of(command_id: str | None) -> CommandSpec | None:
    return COMMANDS.get(command_id or "")


@dataclass
class CommandResult:
    argv: list[str]
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out


def run(
    argv: list[str],
    timeout: int = 600,
    input_text: str | None = None,
    env: dict[str, str] | None = None,
    cwd: str | None = None,
) -> CommandResult:
    """Run a command safely: argv list, no shell, timeout, LANG=C."""
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        raise ValueError("argv must be a non-empty list of strings")
    try:
        cp = subprocess.run(
            argv,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            env=env or tool_env(),
            check=False,
            cwd=cwd,
        )
        return CommandResult(argv, cp.returncode, cp.stdout, cp.stderr)
    except subprocess.TimeoutExpired as exc:
        out = exc.stdout if isinstance(exc.stdout, str) else ""
        return CommandResult(argv, -1, out, "timed out", timed_out=True)
    except OSError as exc:
        return CommandResult(argv, -1, "", str(exc))


# --------------------------------------------------------------------------
# cache-location lookups (read-only, used by the registry when asked to)
# --------------------------------------------------------------------------

TOOL_TIMEOUT = 5
_TOOL_CACHE_DIRS = {
    "gocache": ("go", ("env", "GOCACHE")),
    "gomodcache": ("go", ("env", "GOMODCACHE")),
    "yarn_cache": ("yarn", ("cache", "dir")),
}


def tool_cache_dir(kind: str) -> str | None:
    """Cache directory reported by the tool itself (``go env``, ``yarn cache dir``).

    None when the tool is missing, fails, times out or prints no absolute path;
    callers then fall back to the env var and the built-in default. stdin is
    closed so a corepack download prompt cannot block.
    """
    spec = _TOOL_CACHE_DIRS.get(kind)
    if spec is None:
        return None
    tool, args = spec
    path = which(tool)
    if not path:
        return None
    r = run([path, *args], timeout=TOOL_TIMEOUT, input_text="")
    if not r.ok:
        return None
    lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]
    if not lines or not os.path.isabs(lines[-1]):
        return None
    return lines[-1]


# --------------------------------------------------------------------------
# size probes for command / root items (read-only)
# --------------------------------------------------------------------------


@dataclass
class Probe:
    size: int | None
    approximate: bool = False
    detail: str | None = None


def _docker_df() -> dict[str, dict[str, int]] | None:
    if not docker_accessible():
        return None
    r = run([which("docker") or "docker", "system", "df", "--format", "{{json .}}"], timeout=60)
    return parsers.parse_docker_df(r.stdout) if r.ok else None


def probe(probe_id: str, config: dict | None = None) -> Probe:
    config = config or {}
    if probe_id.startswith("docker_df:"):
        df = _docker_df()
        if df is None:
            return Probe(None, detail=_("Docker not accessible without root"))
        kinds = probe_id.split(":", 1)[1].split("+")
        total = sum(df.get(k, {}).get("reclaimable", 0) for k in kinds)
        return Probe(total, approximate=len(kinds) > 1)
    if probe_id == "journal":
        jc = which("journalctl")
        if not jc:
            return Probe(None)
        r = run([jc, "--disk-usage"], timeout=30)
        usage = parsers.parse_journal_usage(r.stdout + r.stderr)
        keep = int(config.get("journal_size_mb", 200)) * 1024 * 1024
        if not usage:
            return Probe(None, detail=_("journal size needs root"))
        return Probe(
            max(0, usage - keep),
            approximate=True,
            detail=_("journal uses {mib} MiB").format(mib=usage // (1024 * 1024)),
        )
    if probe_id == "snap_disabled":
        snap = which("snap")
        if not snap:
            return Probe(None, detail=_("snapd not installed"))
        r = run([snap, "list", "--all", "--color=never", "--unicode=never"], timeout=60)
        total = 0
        names = []
        for name, rev in parsers.disabled_snaps(r.stdout):
            names.append(f"{name} r{rev}")
            try:
                st = os.lstat(f"/var/lib/snapd/snaps/{name}_{rev}.snap")
                total += st.st_blocks * 512
            except OSError:
                pass
        return Probe(total, detail=", ".join(names) or None)
    if probe_id == "apt_autoremove":
        apt = which("apt-get")
        if not apt:
            return Probe(None)
        r = run([apt, "-s", "autoremove", "--purge"], timeout=120)
        pkgs = parsers.parse_apt_simulation(r.stdout)
        if not pkgs:
            return Probe(0)
        q = run(["dpkg-query", "-W", "-f=${Installed-Size}\n", *pkgs], timeout=60)
        return Probe(parsers.parse_installed_sizes(q.stdout), detail=" ".join(pkgs))
    if probe_id in ("flatpak_user_unused", "flatpak_system_unused"):
        fp = which("flatpak")
        if not fp:
            return Probe(None, detail=_("flatpak not installed"))
        scope = "--user" if probe_id == "flatpak_user_unused" else "--system"
        rts = run([fp, "list", scope, "--runtime", "--columns=application,branch,size"], timeout=60)
        apps = run([fp, "list", "--app", "--columns=runtime"], timeout=60)
        size, names = parsers.estimate_unused_flatpak(rts.stdout, apps.stdout)
        return Probe(size, approximate=True, detail=", ".join(names) or None)
    return Probe(None)
