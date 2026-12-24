"""The fixed allow-list of unprivileged tool commands (data only; running them is infrastructure).

Command ids come from cleaner definitions; anything not in :data:`COMMANDS` is rejected at
registry load.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass(frozen=True)
class CommandSpec:
    tools: tuple[str, ...]  # first one found on PATH is used as argv[0]
    args: tuple[str, ...]
    timeout: int = 600
    then_delete: bool = False  # run, then also delete the option's targets
    needs_docker: bool = False
    extra_tools: tuple[str, ...] = field(default=())  # conda: also try these install dirs
    entry_re: str | None = None  # per-entry command: the entry must fullmatch this regex
    entry_kind: str = "name"  # "name": the row's entry name; "path": its absolute path
    gate: str | None = None  # version gate, e.g. "docker_api>=1.42" (unknown = unavailable)
    cwd_from: str | None = None  # run in a directory taken from the entry ("bazel_workspace")


_OLLAMA_REF = (
    r"(?:[a-z0-9][a-z0-9.-]{0,252}/)?(?:[A-Za-z0-9][A-Za-z0-9._-]{0,127}/)?"
    r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}:[A-Za-z0-9._-]{1,128}"
)


COMMANDS: dict[str, CommandSpec] = {
    "pip.purge": CommandSpec(("pip3", "pip"), ("cache", "purge")),
    "uv.clean": CommandSpec(("uv",), ("cache", "clean")),
    "npm.clean": CommandSpec(("npm",), ("cache", "clean", "--force")),
    "yarn.clean": CommandSpec(("yarn",), ("cache", "clean")),
    "yarn.clean_mirror": CommandSpec(("yarn",), ("cache", "clean", "--mirror")),
    "hf.prune": CommandSpec(("hf",), ("cache", "prune", "-y"), gate="hf>=1.0"),  # detached revisions only
    "pnpm.prune": CommandSpec(("pnpm",), ("store", "prune")),
    "go.cache": CommandSpec(("go",), ("clean", "-cache")),
    "go.modcache": CommandSpec(("go",), ("clean", "-modcache")),
    "gradle.stop": CommandSpec(("gradle",), ("--stop",), timeout=60, then_delete=True),
    "dotnet.nuget": CommandSpec(("dotnet",), ("nuget", "locals", "all", "--clear")),
    "conda.clean": CommandSpec(
        ("conda", "mamba"),
        ("clean", "--all", "-y"),
        extra_tools=(
            "~/miniforge3/bin/conda",
            "~/miniconda3/bin/conda",
            "~/anaconda3/bin/conda",
            "~/mambaforge/bin/conda",
        ),
    ),
    "composer.clear": CommandSpec(("composer",), ("clear-cache",)),
    "gem.cleanup": CommandSpec(("gem",), ("cleanup",)),
    "brew.cleanup": CommandSpec(
        ("brew",), ("cleanup", "--prune=all"), extra_tools=("/home/linuxbrew/.linuxbrew/bin/brew",)
    ),
    "flatpak.user_unused": CommandSpec(("flatpak",), ("uninstall", "--user", "--unused", "-y")),
    "docker.builder": CommandSpec(("docker",), ("builder", "prune", "-f"), needs_docker=True),
    "docker.builder_all": CommandSpec(("docker",), ("builder", "prune", "-f", "--all"), needs_docker=True),
    "docker.builder_old": CommandSpec(
        ("docker",), ("builder", "prune", "-f", "--filter", "until=168h"), needs_docker=True
    ),
    "docker.system": CommandSpec(("docker",), ("system", "prune", "-f"), needs_docker=True),
    "docker.images_all": CommandSpec(("docker",), ("image", "prune", "-a", "-f"), needs_docker=True),
    "docker.volumes": CommandSpec(("docker",), ("volume", "prune", "-f"), needs_docker=True, gate="docker_api>=1.42"),
    "docker.volumes_all": CommandSpec(("docker",), ("volume", "prune", "-a", "-f"), needs_docker=True),
    "ollama.rm": CommandSpec(("ollama",), ("rm", "{entry}"), entry_re=_OLLAMA_REF),
    "rustup.uninstall": CommandSpec(
        ("rustup",), ("toolchain", "uninstall", "{entry}"), entry_re=r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}"
    ),
    "bazel.expunge": CommandSpec(
        ("bazel",),
        ("--output_base={entry}", "clean", "--expunge"),
        entry_kind="path",
        cwd_from="bazel_workspace",
        entry_re=r"/[A-Za-z0-9._/-]+/_bazel_[A-Za-z0-9._-]+/[0-9a-f]{32}",
    ),
    "podman.prune": CommandSpec(("podman",), ("system", "prune", "-f")),
    "podman.prune_all": CommandSpec(("podman",), ("system", "prune", "-a", "-f")),
    "ccache.clear": CommandSpec(("ccache",), ("-C",)),
    "sccache.stop": CommandSpec(("sccache",), ("--stop-server",), timeout=60, then_delete=True),
    "precommit.gc": CommandSpec(("pre-commit",), ("gc",)),
    "mise.prune": CommandSpec(("mise",), ("cache", "prune")),
    "conan.clean": CommandSpec(("conan",), ("cache", "clean", "*")),
}


def validate_entry(spec: CommandSpec, entry: str | None) -> None:
    """Raise ``ValueError`` unless *entry* is acceptable for *spec* (see :func:`render_args`)."""
    if spec.entry_re is None:
        if entry is not None:
            raise ValueError("this command takes no entry")
        return
    if not entry:
        raise ValueError("entry required")
    if entry.startswith("-"):
        raise ValueError("entry must not start with '-'")
    if any(c.isspace() for c in entry) or "\x00" in entry or ".." in entry:
        raise ValueError("entry contains forbidden characters")
    if not re.fullmatch(spec.entry_re, entry):
        raise ValueError("entry does not match the allowed pattern")


def render_args(spec: CommandSpec, entry: str | None) -> tuple[str, ...]:
    """The spec's args with ``{entry}`` replaced by the validated *entry*."""
    validate_entry(spec, entry)
    if entry is None:
        return spec.args
    return tuple(a.replace("{entry}", entry) for a in spec.args)
