---
name: software-design
description: "Detects a repo's stack (.NET, Python, TypeScript) and hosting, installs deterministic design gates (lint, types, architecture and dependency rules, file layout and naming, dead code, tests) behind silent hooks for Claude Code, Cursor, Copilot and git, ratchets them from a baseline, and reviews critical changes. Use for a new project or bounded context, an architecture refactor, a failing design gate, or an escaped defect to turn into a rule."
license: MIT
metadata:
  version: "0.3.0"
---

# Software Design

Guarantees live in tools (layers L1-6: lint and identifier naming, types, architecture fitness and file layout, tests, dead code, mutation); you decide only what tools cannot. All paths below are relative to this skill's folder; run the scripts from the target repo's root.

## Detect

Always first: `scripts/detect.sh --write` prints the profile (stacks, hosting, greenfield or brownfield, monorepo) and writes `design/profile.json`. Then read only `references/stacks/<stack>.md` for each detected stack. Stacks in `unsupported` (Java, Go and others) are never gated; say so instead of improvising a gate. `scripts/preflight.sh` lists missing tools, one `missing: <tool> (<hint>)` line each. `--write` also writes `design/layout.txt` (4 layers, naming, test locations) when absent and never overwrites it; each directive is marked `# detected` or `# suggested`, so review the suggested ones with the user.

## New project or new bounded context

- Pick the architecture style from [architecture-styles.md](references/architecture-styles.md) by hosting. The modular monolith is the default; deviate only with evidence.
- Record the choice, the contexts and the allowed cross-context imports in an ADR under `design/adr/`, from [the ADR template](assets/templates/adr/0001-architecture.md).
- Install: `scripts/install.sh --dry-run`, then `scripts/install.sh` (`--profile`, `--stack`, `--hooks` narrow it). For a file that already exists it prints `merge: <path>` and a snippet instead of editing it; the one exception is appending `design/.preflight-*` to `.gitignore`. It writes `design/profile.json` and `design/layout.txt` only when absent; when it prints `merge: design/profile.json`, rerun `scripts/detect.sh --write`. That happens on every install after install added a template manifest (for example `pyproject.toml` in a `requirements.txt`-only repo) until detect is rerun, because the manifest can change detection.
- The invariants the gates enforce are in [invariants.md](references/invariants.md); the contracts behind the scripts are in [contract.md](references/contract.md); hook facts per harness are in [hooks.md](references/hooks.md).

## Existing project

- `scripts/baseline.sh` records current violations once into `design/baseline/` (`--hotspots` previews the worst files and writes nothing). It refuses to overwrite a baselined stack without `--force`; `--force` is for the user to run, never the agent.
- `scripts/ratchet.sh` runs inside `gate --scope full`: new violations fail, fixed ones lower the baseline.
- A baseline only goes down. A failing ratchet means fix the code.

## While working

- `scripts/gate --scope file|closure|full` fixes, then checks, and prints nothing when clean. You pick the scope and `--timeout`; `file` for one file, `closure` for a change and its dependents, `full` for the whole repo plus the ratchet. Hooks run the gate for you.
- Output is `path:line rule message` (the layout check reports `layout/*` rules such as `layout/misplaced`, `layout/naming`, `layout/test-location`) plus a final `rerun:` line. Fix what it prints, then rerun that command.
- A `software-design: skipped <reason>` notice means the gate could not run (missing tool, timeout, no git), not that the code passed.
- Use the stack's codemod or refactoring tool for a rename or move across files, and delete the superseded pattern instead of leaving two.

## Do not

- Do not weaken, skip or delete a test or assertion, or add `.skip` or `.only`, to get a gate green.
- Do not add a cross-context import that the ADR does not allow; change the ADR first.
- Never edit, regenerate or raise anything under `design/baseline/`.
- Do not broaden a database transaction or add catch-and-continue on a write path.
- Do not call a live API from a typed client without an explicit API version.
- Do not move or rename files to satisfy a `layout/*` violation without the user's agreement; record it with `baseline.sh --stack layout` (the user runs it, adding `--force` when a layout baseline already exists) instead.
- Never write your own gate entry into an existing hook config; merge exactly the snippet `install.sh` printed.
- Do not hand-edit `design/profile.json`; rerun `scripts/detect.sh --write`.

## Critical surfaces only

For a surface the ADR names as critical, or a new bounded context, apply [review-checklist.md](references/review-checklist.md) once, or spawn one reviewer subagent with that checklist and the diff. Skip it elsewhere.

## After an escaped defect

`scripts/postmortem.sh <slug> --artifact <path> [--layer 1..5]` writes `design/replay/<slug>.yaml` from a failing test, lint rule, type, fitness rule or runtime assertion. A prose-only fix is refused, so the lesson ends up as a check.

## Profiles

`lean` (default, for frontier models): closure gate at stop plus a full gate on pre-push. `strict` (for lower-tier models): adds the post-edit hook (Claude Code: the file gate on PostToolUse; Cursor: auto-fix only; Copilot: nothing of its own beyond lean, but it also reads `.claude/settings.json`, so installed Claude strict hooks may fire under Copilot too; see [hooks.md](references/hooks.md) "Double runs") and, with lefthook, a pre-commit file gate. Choose with `scripts/install.sh --profile`.

If the skill folder is outside the target repo, `install.sh` refuses and suggests `npx skills add kdcllc/skills --skill software-design`; `--allow-absolute` writes machine-specific hook paths and warns.
