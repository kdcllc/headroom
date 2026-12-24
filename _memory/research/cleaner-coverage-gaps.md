---
title: "Cleaner coverage gaps for Ubuntu 22.04 developer workstations"
topic: cleaner-coverage-gaps
date: 2026-12-24
status: shipped
recheck_by: 2027-06-30
shipped_in: []
goals: [cleaner-coverage-2026]
supersedes: []
memory: [20261224T135107Z-635ae698]
---

# Cleaner coverage gaps for Ubuntu 22.04 developer workstations

## Question

Headroom already implements every location in its original spec (jammy-cleaner-claude-prompt.md §4). What large, regenerable data on a 2026 developer machine does it still miss? Which current choices are wrong or risky? Which features from comparable tools are worth adding without breaking the safety model?

## Load-bearing conclusions

- The biggest misses are local AI model stores (Ollama, LM Studio, Chrome/Edge on-device model), rootless Podman storage, rustup toolchains, Bazel output bases and the VS Code C/C++ `ipch` cache (`~/.cache/vscode-cpptools`, legacy `~/.vscode-cpptools`).
- Many smaller dev caches (Bun, Deno, ccache/sccache, pre-commit, mise, SDKMAN, Conan, vcpkg, Steam shader cache) each have an official clean command. Most of them already appear as anonymous Caution rows under `~/.cache`; giving them named rows adds the right command and rating.
- `docker volume prune` removes named volumes on Engine < 23 (API < 1.42). Headroom must check the server API version before offering the "anonymous volumes" option.
- Coding-agent CLI data (Claude Code, Codex, Gemini CLI, Copilot CLI) is user data: transcripts, memory, auth. At most `log/` dirs may be offered; everything else stays protected or report only.
- Profiles inside allow-listed roots (Flatpak Firefox `~/.var/app/org.mozilla.firefox/.mozilla`, Thunderbird deb/snap/Flatpak) must be deny-listed before any cleaner targets those apps.
- `/var/lib/snapd/seed` must never be offered; Flatpak OSTree repos are never `rm`-ed (only `ostree prune`).

## Per-question findings

Confidence: **high** = official source · **medium** = several independent sources · **low** = inferred or single community source.

### Q1–Q5: locations

Additions with paths, commands and ratings are tabulated in the report (`_memory/work/research/cleaner-coverage-gaps/report.md`). High: cpptools, Bazel, ccache, sccache, mise, Conan, vcpkg, Deno, Bun, HF `hf cache` v1.0 commands, Copilot CLI `~/.copilot`. Medium: Ollama paths, Podman prune, Steam, rustup. Low: VS Code fork folder names, Telegram, Zoom, Thunderbird snap, PackageKit, fwupd, LXD, Nix, Pulumi, minikube.

### Q6: corrections

Verified against code in `_memory/work/research/cleaner-coverage-gaps/review.md`:
- **Real:** the Docker API-version gate (high); `GraphiteDawnCache` missing from the Electron templates; `hf` version detection; Yarn Berry `--mirror` semantics; Firefox Flatpak and Thunderbird profile deny entries; a credential-file deny pattern under `~/.cache` (the HF token itself is already excluded).
- **Not needed:** Go modcache (already command-only) and user Flatpak unused runtimes (already covered).

### Q7: features

Ranked by value against risk:
1. Headless CLI (`--dry-run --json`).
2. User exclusion rules.
3. Size history ("what grew").
4. Stale-project age policy.
5. Low-space notification with a scheduled scan (no auto-clean).
6. Downloads age policy.
7. Scoped duplicate finder.

Never: RAM, sysctl or startup "optimizers", or history shredding. Confidence: low (comparative, unverified).

## Decisions

- **Adopted:** none yet (planning pending).
- **Rejected:** offering agent transcripts or auth for deletion; touching `/var/lib/snapd/seed`; raw deletion of Podman overlay or OSTree objects.

## Open questions

- VS Code fork folder names (Windsurf, Kiro, Trae, Void): read `product.json` at runtime?
- JetBrains 2025/2026 cache layout; `component_crx_cache` safety; PackageKit/fwupd cleanup; Firefox ≥147 XDG profile move.
- Unconfirmed commands: Dart `PUB_CACHE`, pyenv `cache/`, Terraform plugin cache, SDKMAN `flush`.

## Sources

1. External research report, 2026-12-24: condensed in `_memory/work/research/cleaner-coverage-gaps/report.md`. Key official sources it cites: docs.docker.com (volume prune), huggingface.co (v1.0 migration, manage-cache), code.visualstudio.com C++ FAQ, vscode-cpptools discussion #10637, bazel.build reference, ccache.dev, mozilla/sccache, mise.jdx.dev, docs.conan.io, learn.microsoft.com (vcpkg), docs.deno.com, bun.com, docs.github.com (Copilot CLI), code.claude.com settings, zed.dev.
