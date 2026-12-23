"""The fixed allow-list of unprivileged tool commands (data only; running them is infrastructure).

Command ids come from cleaner definitions; anything not in :data:`COMMANDS` is rejected at
registry load.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class CommandSpec:
    tools: tuple[str, ...]          # first one found on PATH is used as argv[0]
    args: tuple[str, ...]
    timeout: int = 600
    then_delete: bool = False       # run, then also delete the option's targets
    needs_docker: bool = False
    extra_tools: tuple[str, ...] = field(default=())  # conda: also try these install dirs


COMMANDS: dict[str, CommandSpec] = {
    "pip.purge": CommandSpec(("pip3", "pip"), ("cache", "purge")),
    "uv.clean": CommandSpec(("uv",), ("cache", "clean")),
    "npm.clean": CommandSpec(("npm",), ("cache", "clean", "--force")),
    "yarn.clean": CommandSpec(("yarn",), ("cache", "clean")),
    "yarn.clean_mirror": CommandSpec(("yarn",), ("cache", "clean", "--mirror")),
    "hf.prune": CommandSpec(("hf",), ("cache", "prune", "-y")),  # detached revisions only
    "pnpm.prune": CommandSpec(("pnpm",), ("store", "prune")),
    "go.cache": CommandSpec(("go",), ("clean", "-cache")),
    "go.modcache": CommandSpec(("go",), ("clean", "-modcache")),
    "gradle.stop": CommandSpec(("gradle",), ("--stop",), timeout=60, then_delete=True),
    "dotnet.nuget": CommandSpec(("dotnet",), ("nuget", "locals", "all", "--clear")),
    "conda.clean": CommandSpec(("conda", "mamba"), ("clean", "--all", "-y"),
                               extra_tools=("~/miniforge3/bin/conda", "~/miniconda3/bin/conda",
                                            "~/anaconda3/bin/conda", "~/mambaforge/bin/conda")),
    "composer.clear": CommandSpec(("composer",), ("clear-cache",)),
    "gem.cleanup": CommandSpec(("gem",), ("cleanup",)),
    "brew.cleanup": CommandSpec(("brew",), ("cleanup", "--prune=all"),
                                extra_tools=("/home/linuxbrew/.linuxbrew/bin/brew",)),
    "flatpak.user_unused": CommandSpec(("flatpak",), ("uninstall", "--user", "--unused", "-y")),
    "docker.builder": CommandSpec(("docker",), ("builder", "prune", "-f"), needs_docker=True),
    "docker.builder_all": CommandSpec(("docker",), ("builder", "prune", "-f", "--all"),
                                      needs_docker=True),
    "docker.builder_old": CommandSpec(("docker",), ("builder", "prune", "-f", "--filter", "until=168h"),
                                      needs_docker=True),
    "docker.system": CommandSpec(("docker",), ("system", "prune", "-f"), needs_docker=True),
    "docker.images_all": CommandSpec(("docker",), ("image", "prune", "-a", "-f"), needs_docker=True),
    "docker.volumes": CommandSpec(("docker",), ("volume", "prune", "-f"), needs_docker=True),
    "docker.volumes_all": CommandSpec(("docker",), ("volume", "prune", "-a", "-f"), needs_docker=True),
}
