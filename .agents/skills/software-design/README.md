# software-design

[![skills.sh](https://skills.sh/b/kdcllc/skills)](https://skills.sh/kdcllc/skills/software-design)

Detects your stack (.NET, Python, TypeScript) and hosting, installs deterministic design gates behind silent hooks for Claude Code, Cursor, Copilot and git, ratchets them from a baseline, and reviews critical changes. Use it for a new project or bounded context, an architecture refactor, a failing gate, or an escaped defect.

## Why

Published design skills are mostly prose, and prose rarely helps: in SWE-Skills-Bench, 92 of 98 public software-engineering skills were ineffective and 2 were harmful. Architecture holds through fitness functions, not prompts, and the rules that do help an agent are negative constraints ("do not ..."), not positive guidance. So this skill puts guarantees in tools (format, types, architecture rules, dead code, tests) and keeps the instructions to a short list of what tools cannot decide.

Hooks that print on success get re-read as context every turn, so the gate is silent when clean and prints at most 20 short `path:line rule message` lines when it is not. The research behind these choices is in the [research brief](https://github.com/kdcllc/skills/blob/master/_memory/research/software-design.md).

## Install

```bash
npx skills add kdcllc/skills --skill software-design
```

That works for Claude Code, Cursor, GitHub Copilot, Codex, Windsurf, Gemini CLI and any other agent that reads skills. Add `-g` to install for your user instead of the current project, or `-a <agent>` to target one agent.

Other ways to install:

| Where | Command |
| --- | --- |
| GitHub CLI (`gh` 2.90+) | `gh skill install kdcllc/skills software-design` |
| Claude Code (whole pack) | `/plugin marketplace add kdcllc/skills` then `/plugin install kdcllc-skills@kdcllc` |
| Copilot CLI (whole pack) | `copilot plugin marketplace add kdcllc/skills` then `copilot plugin install kdcllc-skills@kdcllc` |
| Pin to a release | `npx skills add kdcllc/skills#software-design/vX.Y.Z --skill software-design` ([releases](https://github.com/kdcllc/skills/releases)) |

Every install channel (Codex, Cursor marketplace) is described in the [repository README](https://github.com/kdcllc/skills#install).

## Prerequisites

- `bash` and `git` for every stack.
- .NET: the .NET SDK 8 or later.
- Python: `ruff` and `pyright` on `PATH`; optional `lint-imports` (import-linter) and `vulture`.
- TypeScript: Node, with `typescript` and `@biomejs/biome` as devDependencies (ESLint and Prettier are used instead when the repo already configures them). Yarn PnP is not supported by the gate; use `nodeLinker: node-modules`. See [the TypeScript reference](references/stacks/typescript.md).
- Optional for TypeScript: `depcruise` (dependency-cruiser) and `knip`.
- [lefthook](https://lefthook.dev) for the git hooks.

`scripts/preflight.sh` prints one `missing: <tool> (<hint>)` line per missing tool.

## Use it

Ask your agent in plain language; the skill's [instructions](./SKILL.md) tell it which script to run. Every scenario below also has a direct command, with `S=.agents/skills/software-design/scripts` (adjust the path for your agent).

### Set up gates in a new project

**You say:** "Set up design gates for this new service."

**What the agent does:**

1. Runs `scripts/detect.sh --write` to find the stack, hosting and greenfield or brownfield mode.
2. Picks an architecture style from `references/architecture-styles.md` and records it in an ADR under `design/adr/`.
3. Runs `scripts/install.sh --dry-run`, then `scripts/install.sh`. It prints `merge: <path>` and a snippet for any existing file it will not edit.

**What you get:** `design/profile.json`, hook configs and stack config files where they were absent (see "What it writes in your repo"). A clean gate prints nothing afterwards.

**Run it yourself:**

```bash
$S/detect.sh --write
$S/install.sh --dry-run
$S/install.sh
```

### Adopt it in an existing repo

**You say:** "Add design gates to this existing Python service without breaking everything."

**What the agent does:**

1. Runs `scripts/detect.sh --write`, which reports brownfield.
2. Installs as above, then tells you to record the baseline. `scripts/baseline.sh --force` is for you to run, never the agent.
3. Runs `scripts/gate --scope full`. Existing violations are baselined; new ones fail.

**What you get:** `design/baseline/` holding today's violations. The ratchet only lets that count go down.

**Run it yourself:**

```bash
$S/baseline.sh --hotspots   # preview the worst files, writes nothing
$S/baseline.sh              # record once; commit design/baseline/
$S/gate --scope full
```

### Review the suggested layout

**You say:** "Check the layout file you wrote and baseline what already breaks it."

**What the agent does:**

1. Opens `design/layout.txt`. Each `layer`, `naming` and `tests` line ends in `# detected` (read from your repo) or `# suggested` (the stack standard, used when the repo gave no clear answer).
2. Asks you to correct the suggested lines, for example a `layer` directory that does not exist yet or the wrong naming style.
3. Runs `scripts/gate --scope full`. Existing problems print as `layout/misplaced`, `layout/naming` or `layout/test-location` lines. It does not move or rename files to silence them without your agreement.

**What you get:** the `layout` unit checks that each source file under the source root sits in a declared layer dir, is named in the declared style, and that tests sit in the declared test locations (the stack's architecture rules check which layer may import which). In a repo that already has a baseline, record the existing layout violations yourself with `baseline.sh --stack layout`, adding `--force` if a layout baseline already exists; new violations then fail and fixed ones lower the count.

**Run it yourself:**

```bash
$S/detect.sh --write              # writes design/layout.txt when absent
$S/baseline.sh --stack layout     # you run this; commit design/baseline/
$S/gate --scope full
```

### Fix a failing gate

**You say:** "The design gate failed, help me fix it."

**What the agent does:**

1. Reads the `path:line rule message` lines and the final `rerun:` line.
2. Fixes the code. It does not weaken or skip a test, and never edits `design/baseline/`.
3. Runs the `rerun:` command until it exits 0 with no output.

**What you get:** the gate exits 2 and prints lines in this format ([contract.md](references/contract.md) section 4):

```text
src/app/orders.py:42 reportGeneralTypeIssues "str" is not assignable to "int"
src/app/orders.py:57 F401 `os` imported but unused
… 3 more
rerun: scripts/gate --scope closure --harness claude
```

The `rerun:` path is relative to the skill folder, so run it as `$S/gate …` (`$S` as defined at the top of Use it). The `--harness` value is whichever agent called the gate (`claude` in the sample).

A `software-design: skipped <reason>` line means the gate could not run, not that the code passed.

**Run it yourself:** `$S/gate --scope closure --harness none; echo $?`

### Turn an escaped defect into a rule

**You say:** "This bug escaped to production; turn it into a rule."

**What the agent does:**

1. Writes or finds a failing test, lint rule, type, fitness rule or runtime assertion that catches the bug.
2. Runs `scripts/postmortem.sh <slug> --artifact <path>`. A prose-only fix is refused.

**What you get:** `design/replay/<slug>.yaml`, which links the defect to its check.

**Run it yourself:** `$S/postmortem.sh <slug> --artifact <path-to-test-or-rule> [--layer 1..5]`

## Quick start

Ask your agent in plain language ("Set up design gates for this new service", "The design gate failed, help me fix it", "This bug escaped to production; turn it into a rule"), or run the scripts from the repo root. Paths assume the skill is vendored at `.agents/skills/software-design`; adjust for your agent.

```bash
S=.agents/skills/software-design/scripts
$S/detect.sh --write        # stack, hosting, greenfield or brownfield
$S/install.sh --dry-run     # preview, then run without --dry-run
$S/baseline.sh              # brownfield only: record existing violations once
$S/gate --scope full        # check the whole repo and the ratchet
```

When a defect escapes, turn it into a check: `$S/postmortem.sh <slug> --artifact <path-to-test-or-rule>`.

## Profiles

| Profile | For | Hooks |
| --- | --- | --- |
| `lean` (default) | frontier models | closure gate when the agent stops, plus a full gate on `git push` |
| `strict` | lower-tier models | lean, plus a file gate after each edit (Claude Code) or auto-fix after each edit (Cursor; Copilot adds no strict hook of its own but reads `.claude/settings.json`, so Claude strict hooks may also fire there, see `references/hooks.md` "Double runs"), and with lefthook a file gate on `git commit` |

Choose with `install.sh --profile lean|strict`. Narrow the install with `--stack` and `--hooks claude,cursor,copilot,git`.

## What it writes in your repo

- `design/`: `profile.json`, `layout.txt` (where each layer lives, how files are named, where tests go; written only when absent and never overwritten), `baseline/`, `adr/`, `replay/` (post-mortem output) and the `.preflight-*` cache (added to `.gitignore`).
- Hook configs, only where absent: `.claude/settings.json`, `.cursor/hooks.json`, `.github/hooks/software-design.json`, `lefthook.yml` (when a lefthook config exists under another name or format, such as TOML or JSON, the snippet is printed in that format).
- Stack files, only where absent: lint and architecture configs, `lefthook-<stack>.yml` fragments and a CI workflow per stack.

`install.sh` creates missing files and never edits an existing one, except appending `design/.preflight-*` to `.gitignore`. For an existing file that differs from the template it prints `merge: <path>` and the snippet to add by hand. It writes `design/profile.json` only when absent (when it exists, `install.sh` prints `merge: design/profile.json` and the detected profile only if the detected profile differs from the existing file; rerun `detect.sh --write`). It prints nothing when everything is already installed from the templates. If the skill folder is outside the target repo, it refuses and suggests `npx skills add kdcllc/skills --skill software-design`; `--allow-absolute` writes machine-specific hook paths and warns that the result is not portable.

## Supported stacks

.NET, Python and TypeScript. Java and Go are not supported yet; they appear under `unsupported` in the profile and are never gated.

## Troubleshooting

- **Hooks print nothing.** That is the design: a clean gate is silent. Run `scripts/gate --scope closure --harness none; echo $?` to see it work: a clean run prints only `0`.
- **A `merge: <path>` snippet was printed.** The file already existed, so it was left alone. Merge the snippet by hand. The snippet keeps printing until the file matches the template exactly; it is safe to ignore once merged.
- **`software-design: skipped <stack>: <tool> not found`.** An optional tool is missing. Under an editor hook (Claude Code, Cursor, Copilot) this is one notice and the hook exits 0; under git hooks and CI the gate exits 1. Install the tool.
- **The strict post-edit hook does nothing.** It skips silently when the gate is not installed at the recorded path, such as on a fresh clone without the skill.
- **The gate seems to run twice per change.** Copilot also runs `.claude/settings.json` hooks, so a repo with both may run the gate twice. That costs time only. Cursor is deduplicated.
- **Yarn PnP reports every tool as not found.** Use `nodeLinker: node-modules`.

## More

- [SKILL.md](SKILL.md) for the instructions the agent follows
- [references/hooks.md](references/hooks.md) for what each harness runs
- [CHANGELOG.md](CHANGELOG.md) for release history
