# software-design contract

Interfaces for the `software-design` skill. Scripts, templates, hooks, tests and docs build
against this file. Changes go through a reviewed contract edit; a gap found while building is
reported as a follow-up and fixed in such an edit. All scripts are Bash 3.2-compatible, use POSIX
tools only, and never need `jq`, Python or Node.

## 1. Profile

`scripts/detect.sh [root]` inspects `root` (default `.`) and prints one JSON object on stdout. With
`--write` it also writes the same bytes to `<root>/design/profile.json`. It writes JSON without `jq`
and exits 0 even when nothing is detected.

| Key | Type | Values |
| --- | --- | --- |
| `stacks` | array of string | any of `dotnet`, `python`, `typescript`; `[]` when none |
| `unsupported` | array of string | open list of detected-but-unsupported stack names (`java`, `go`, `other`, ...), never gated |
| `hosting` | string | `app-service`, `functions`, `container-apps`, `aks`, `lambda`, `ecs`, `on-prem`, `unknown` |
| `mode` | string | `greenfield` (no source files for any stack) or `brownfield` |
| `signals` | array of string | repo-relative `path` strings that produced the detection |
| `monorepo` | bool | `true` when more than one project root or stack manifest is found |

Hosting precedence when several signals match, by signal source, first wins: (1) the `host:` value in `azure.yaml` (`appservice` → `app-service`, `containerapp` → `container-apps`, `function` → `functions`, `aks` → `aks`); (2) `host.json` → `functions`; (3) Bicep/Terraform resource types (`Microsoft.Web/sites` with kind `functionapp` → `functions`, other `Microsoft.Web/sites` → `app-service`, `Microsoft.App/containerApps` → `container-apps`, `azurerm_kubernetes_cluster`, Kubernetes manifests or Helm `Chart.yaml` → `aks`); (4) `serverless.yml`, a SAM `template.yaml` with `AWS::Serverless`, or `cdk.json` → `lambda`; (5) an ECS task-definition JSON → `ecs`; (6) a `Dockerfile` alone → `container-apps`; otherwise `unknown`. `on-prem` is never auto-detected; it is set only by the user. A root that is not a directory prints one stderr line (`software-design: root not found: <root>`) and exits 1.

`scripts/preflight.sh` checks these tools per detected stack:

- `dotnet`: `dotnet`
- `python`: `python3`, `ruff`, `pyright`, plus `lint-imports` when `.importlinter` exists at the repo root
- `typescript`: `node`, `npx`

Preflight prints one `missing: <tool> (<hint>)` line per absent tool and exits 0.

Example:

```json
{"stacks":["python","typescript"],"unsupported":["go"],"hosting":"container-apps","mode":"brownfield","signals":["pyproject.toml","package.json","go.mod","Dockerfile"],"monorepo":true}
```

## 2. Gate CLI

```
scripts/gate --scope file|closure|full [--harness claude|cursor|copilot|git|none]
             [--timeout SECONDS] [--stack S] [PATH...]
```

Auto-fix runs first (formatters, `--fix` linters), then the checks run. Defaults:

- `--harness none`.
- `--timeout`: 60 for `file`, 600 for `closure`, none (no limit) for `full`. A timeout is an
  infrastructure error (section 3).
- `--stack S`: the name of any adapter file under `scripts/stacks/` (`dotnet`, `python`, `typescript` in v1; `_example` for tests), repeatable. When absent the gate runs every
  stack that `detect.sh` reports (absent means all detected).
- `PATH...`: files to check under `--scope file`. When absent under `--scope file`, the files changed
  in `git diff HEAD` (staged plus unstaged). Without git, or outside a work tree, that is an
  infrastructure error per section 3. `closure` and `full` ignore `PATH...`. A `--stack` naming a stack `detect.sh` did not report runs that adapter anyway when `scripts/stacks/<stack>.sh` exists, else it is an infrastructure error (1) for that stack. An empty change set under `--scope file` exits 0 silently.

Scopes: `file` runs fix and the per-file checks on the named files; `closure` runs the checks over
the changed files and what depends on them; `full` runs every check over the whole repo, plus the
baseline comparison (section 7).

Example: `scripts/gate --scope closure --harness claude`.

## 3. Exit codes

| Code | Meaning |
| --- | --- |
| 0 | Clean. Prints nothing (zero bytes on stdout and stderr). |
| 2 | Actionable failures (section 4 output). |
| 1 | Infrastructure error (missing tool, no git, timeout, bad arguments). Only for `--harness git|none`. |

Under `--harness claude|cursor|copilot` an infrastructure error exits 0 and prints exactly one stderr
line, `software-design: skipped <entry>[; <entry>...]`, for example `software-design: skipped python: ruff not found`.
An entry is `<unit>: <reason>` or a bare `<reason>`. A unit is a stack name, `diff-guard`, `ratchet` or `layout`; a bare reason marks a gate-level condition (bad arguments, no temp dir, not a git repo), for example `software-design: skipped not a git repo`.
Hooks never block on infrastructure problems.

The `layout` unit runs in every scope and only when `design/layout.txt` exists; without that file
the unit is not run (no skip line, no output). Under `file` it checks only the given files; under
`closure` and `full` it checks every tracked and untracked-not-ignored file
(`git ls-files --cached --others --exclude-standard`, falling back to `find` outside git).
Interface: `scripts/layout.sh check [--scope file|closure|full] [--stack <comma-list>] [FILES...]`.
Without `--stack` it checks every stack that has directives in `layout.txt`. The gate passes
`--stack` to the unit only when the user gave `gate --stack <list>` explicitly (not for the default
detected-stack selection); the unit then checks only those stacks' directives and prints nothing
(exit 0) when none of them has a directive.

**Precedence for mixed multi-stack runs.** The gate runs every selected adapter, then decides:

1. Any adapter returned 2 (violations): exit 2, print the section 4 output. Skip notices for adapters
   that returned 1 are printed before the violation output (stderr for claude|cursor|copilot, stdout for git|none), so `rerun:` stays the final line.
2. Else any adapter returned 1: apply the harness rule above (`git|none` exit 1; `claude|cursor|copilot`
   exit 0 plus the notice).
3. Else exit 0, silent.

A timeout counts as infrastructure (1) for that adapter. The violation lines it already emitted pass
through the section 7 baseline filter first; only the non-baselined lines are kept, and they make the
run exit 2.

An adapter that returns 2 but also had a tool fail without diagnostics writes one stderr line,
`software-design: skipped <reason>` (section 6). The gate turns such a line into a skip entry
`<unit>: <reason>` (printed before the violations per the precedence rule); the unit's non-baselined
violations are still kept and make the run exit 2.
When every violation line of that unit is baselined, the unit counts as an infrastructure result
(harness rule above), never silent.
An exit-2 unit whose stdout holds no violation lines and whose stderr holds a
`software-design: skipped <reason>` line is a skip (an infrastructure result), reported like other
skips (entry `<unit>: <reason>`). An exit-2 unit with neither keeps rule 1.

Outside a git work tree, `--scope file` with no paths reports the bare entry `not a git repo`.
`--scope closure|full` still runs the adapters, and diff-guard reports the entry
`diff-guard: not a git repo`. Under `--harness git|none` the exit-1 rule applies there only when no
unit returned violations (otherwise rule 1 governs and the run exits 2); the hook harnesses exit 0
with the notice, again only when no unit returned violations.

Skip notices are aggregated into one line in total:
`software-design: skipped <entry>[; <entry>...]` (entries as above).

Worked examples (`--harness claude`):

- python returns 2, typescript returns 1 (biome missing): exit 2; stderr has `software-design: skipped typescript: biome not found`, then the
  violation lines and the `rerun:` line.
- python returns 1 (ruff missing), typescript returns 1 (tsc missing): exit 0; stderr is exactly
  `software-design: skipped python: ruff not found; typescript: tsc not found`. Under `--harness git`
  the same run exits 1 with that line on stdout.
- python emits 2 violation lines, then hits `--timeout`: exit 2; `software-design: skipped python: timeout after 60s` precedes the
  2 kept lines.
- python returns 0, typescript returns 0: exit 0, zero bytes.

## 4. Failure output

On exit 2 the gate prints deduplicated violation lines in this shape, one per line:

```
path:line rule message
```

At most 20 violation lines and 2048 bytes of violation lines (the `… N more` and `rerun:` lines are not counted). Deduplication keeps the first occurrence; lines are sorted by path, then numeric line. When truncated it adds `… N more` (N = lines omitted), and
it always ends with one final line, `rerun: <exact command>`, the command that reproduces the result.

```
src/app/orders.py:42 reportGeneralTypeIssues "str" is not assignable to "int"
src/app/orders.py:57 F401 `os` imported but unused
… 3 more
rerun: scripts/gate --scope closure --harness claude
```

Where it goes, by harness:

| Harness | Destination |
| --- | --- |
| `claude` | stderr (hook exit 2 feeds stderr back to the agent) |
| `cursor` | `stop` hook JSON on stdout: `{"followup_message":"<text, newlines escaped>"}` |
| `copilot` | the format task 08 records in `references/hooks.md` from verified vendor docs |
| `git`, `none` | stdout |

## 5. Caller dedupe

Under `--harness claude`, a Cursor caller exits 0 silently without running, because Cursor's native
hook runs the gate. A Cursor caller is: env `CURSOR_PROJECT_DIR` set, or stdin JSON containing
`"cursor_version"` (the signals `skills/agent-kit/templates/tools/kit-guard.sh` `is_cursor_caller`
uses). The `hook_event_name` + `preToolUse` signal at `kit-guard.sh:247` is deliberately not used,
because Copilot sends the same shape.

There is no result cache and no lock. Every other invocation runs the adapters and renders its own
result for its own harness. Copilot also runs `.claude/settings.json` hooks, so a repo with Claude
and Copilot hooks may run the gate twice per change. That costs time only and is documented in
`references/hooks.md` and the README.

## 6. Stack adapter interface

`scripts/stacks/<stack>.sh` is sourced by `gate` and defines these shell functions (`<stack>` is
`dotnet`, `python` or `typescript`). The working directory is the repo root; every path passed in and
printed out is repo-relative with `/` separators. For `closure` and `full` the changed files come from
env `SD_CHANGED_FILES` (newline-separated, repo-relative), set by `gate` from `git diff --name-only HEAD` plus
untracked files (`git ls-files --others --exclude-standard`).

| Function | Arguments | Returns | stdout |
| --- | --- | --- | --- |
| `sd_<stack>_applies` | `PATH...` (optional; the files in scope) | 0 yes, 1 no | nothing |
| `sd_<stack>_fix` | `PATH...` | always runs the fixer; 0 even if issues remain; 1 only when the tool is missing or crashes | nothing (leftovers are reported by check) |
| `sd_<stack>_check_file` | `PATH...` | 0 clean, 2 violations, 1 infra | `path:line rule message` lines |
| `sd_<stack>_check_closure` | none (uses `SD_CHANGED_FILES`) | 0 / 2 / 1 | `path:line rule message` lines |
| `sd_<stack>_check_full` | none | 0 / 2 / 1 | `path:line rule message` lines |
| `sd_<stack>_fingerprints` | none (whole repo) | 0 on success, 1 infra | one section 7 fingerprint line per violation |
| `sd_<stack>_mutation` | none; optional; called only under `--scope full` when env `SD_MUTATION=1` (default unset = off) | same 0 / 2 / 1 as check | `path:line rule message` lines |

Adapters print nothing else on stdout; diagnostics go to stderr and are not shown to the agent. The
one exception: an adapter that returns 2 and also had a tool fail without diagnostics writes one stderr
line, `software-design: skipped <reason>`, which the gate reads (section 3).

## 7. Baseline fingerprint

Existing violations in a brownfield repo are recorded once and only new ones fail.

- `design/baseline/<stack>-<tool>.txt`: one line per violation, sorted and unique, in the form
  `tool|rule|path|normalized-message`. Line numbers are excluded and whitespace in the message is
  collapsed to single spaces, so moving code does not create a new violation.
- `design/baseline/<stack>.baselined`: an empty file meaning "this stack has been baselined, possibly with zero violations". It adds no lines, so diff-guard never flags it; `ratchet.sh` reads it as a baselined stack; `baseline.sh` refuses to overwrite a stack that has one unless `--force` is given.
- `design/baseline/counts.txt`: one `<stack>-<tool> count` line per baseline file, keyed by the
  baseline file's stem (for example `python-ruff 14` for `design/baseline/python-ruff.txt`); a count
  may only go down. A legacy `<tool> count` line (no stack prefix, for example `ruff 14`) is still
  read as the count for every `<stack>-<tool>` stem whose tool matches when no stem line exists.
  `baseline.sh` and `ratchet.sh` rewrite it with stem lines as described below. The `ratchet/count`
  violation names the stem (`ratchet/count python-ruff 14→15`).
  - Partial-write rule (carry-forward): a writer never lets a stem lose its count when a legacy line
    goes away. `baseline.sh` applies it when it writes any stem of a tool that has a legacy
    `<tool> N` line: every OTHER existing `<stack>-<tool>.txt` baseline file of that tool with no
    stem line gets a `<stack>-<tool> N` line carrying the legacy count, and the legacy line is
    dropped. `ratchet.sh` rewrites the legacy line only for a tool whose count it lowers, after the
    same carry-forward; a legacy line of a tool it does not lower stays unchanged.
  - diff-guard compares each `<stack>-<tool>` key against the base's whole counts.txt (not only changed
    lines). When the base has no stem line for the key, it uses the base's legacy `<tool>` count, so a
    legacy-to-stem rewrite is not a rise from 0.

Example line: `ruff|F401|src/app/orders.py|`os` imported but unused`.

The `layout` unit (section 10) is baselined like a stack with the stem `layout-layout`: the file is
`design/baseline/layout-layout.txt` and the counts key is `layout-layout`. `baseline.sh` and
`ratchet.sh` treat `layout` as a pseudo-stack whose fingerprints come from
`scripts/layout.sh fingerprints`, and the gate filters layout output with the same
`filter_baselined layout`. `layout` is never a `detect.sh` stack and never appears in `stacks`.
`scripts/layout.sh fingerprints` takes no arguments. It checks full scope against
`design/layout.txt` and prints one `layout|<rule>|<path>|<msg>` line per current violation (tool
field `layout`, the section 7 line shape). When `design/layout.txt` exists, `baseline.sh` (default
run) and `ratchet.sh` include the pseudo-stack `layout` by default, and `baseline.sh --stack layout`
selects it alone.

## 8. Profiles

Chosen at install with `scripts/install.sh --profile lean|strict` (default `lean`).

| Profile | For | Hooks |
| --- | --- | --- |
| `lean` | frontier models | Stop/stop closure gate per harness plus lefthook pre-push full gate (`--scope full --harness git`), and nothing else |
| `strict` | lower-tier models | everything in `lean`, plus the post-edit file gate (Claude `PostToolUse` matcher `Edit|Write|MultiEdit`; Cursor `afterFileEdit` auto-fix only) and lefthook pre-commit file scope |

## 9. State paths

In a target repo, `gate`, `ratchet.sh`, `postmortem.sh` and preflight write only these paths
(`detect.sh --write` and `install.sh` also write `design/profile.json`, and `install.sh` writes
the `design/adr/0001-architecture.md` template where `design/adr/` is empty, so "only" is not an
upper bound for those two scripts):

- `design/profile.json`
- `design/layout.txt` (section 10; written when absent by `detect.sh --write` and by `install.sh`,
  never overwritten; `scripts/layout.sh detect` prints a proposal to stdout)
- `design/baseline/`
- `design/adr/`
- `design/replay/` (postmortem output)
- `design/.preflight-<hash>` (preflight cache)

`scripts/install.sh` writes more:

- the `design/` paths above (`design/profile.json`, `design/adr/0001-architecture.md`)
- hook config files per harness (`.claude/settings.json`, `.cursor/hooks.json`,
  `.github/hooks/software-design.json`, and the lefthook config)
- stack templates (including `.github/workflows/software-design-<stack>.yml` and `lefthook-<stack>.yml`)
- a `.gitignore` append (`design/.preflight-*`)

Install rule: it creates missing files, prints a `merge:` snippet for an existing file whose rendered
content differs, appends `.gitignore` entries, and writes `design/profile.json` only when absent
(printing `merge: design/profile.json` when the detected profile differs).

`gate` writes no state of its own. Under `--scope full` it calls `ratchet.sh`, which may only lower
`design/baseline/` (section 7). Other than that, `gate` writes nothing outside stack-native config
files and hook configs; `design/adr/` and `design/replay/` are written by install and postmortem, not by `gate`.

## 10. Layout file

`design/layout.txt` declares where each stack's source lives and how it is named. It is line-based:
`#` comments and blank lines are ignored, fields are separated by whitespace, paths are
repo-relative with `/` and contain no spaces. Directives (exact spelling):

- `layer <stack> <layer> <dir>`: repeatable. `<layer>` is one of `domain application
  infrastructure interfaces`. A file belongs to the layer whose `<dir>` is its longest matching
  prefix, matched per path component: a file belongs to `<dir>` when its path equals `<dir>` or
  starts with `<dir>/` (so `src/app/domain` does not match `src/app/domain_events/x.py`).
- `source <stack> <ext>...`: the file extensions that count as source for that stack (defaults
  written by detect: python `py`, typescript `ts tsx`, dotnet `cs`).
- `naming <stack> file|dir <style>`: `<style>` is one of `snake_case kebab-case camelCase
  PascalCase`.
- `tests <stack> <pattern>`: repeatable. `<pattern>` is a directory prefix ending in `/` or a file
  glob with `*` (for example `tests/`, `*.test.ts`, `**/__tests__/`, `tests/*.Tests/`).
- `exclude <glob>`: repeatable. Paths never checked (defaults written by detect: `**/node_modules/`,
  `**/bin/`, `**/obj/`, `**/.venv/`, `**/dist/`, `**/migrations/`, `**/Migrations/`, so generated,
  vendored and migration dirs are skipped at any depth; and the tool configs `*.config.*`,
  `conftest.py`, `setup.py`, `*.d.ts`).

Glob matching (for `tests` and `exclude`): a pattern with no `/` matches the file's base name
(`test_*.py` matches `src/pkg/x/test_a.py`). A pattern containing `/` matches the repo-relative path
from its start, a trailing `/` meaning "this directory and everything below it". A leading `**/`
means at any depth (`**/__tests__/` matches any path with a `__tests__` component). `*` never
crosses `/` except through `**/`.

Every directive written by detect carries a trailing comment, `# detected` or `# suggested`; the
comment never changes meaning. An unknown directive or a malformed line makes the unit exit 1 with
`layout.txt:<n>: <reason>` on stderr (a configuration error, section 3 "could not run").

**4-layer import rule.** `domain` imports no other layer; `application` imports only `domain`;
`infrastructure` and `interfaces` may import `application`, `domain` and each other. There is no
peer rule: entrypoints such as ASP.NET `Program.cs` in the interfaces project compose
infrastructure.

### Detection

`scripts/layout.sh detect [<root>]` prints, for each detected stack, the directives.

- `layer` dirs come from existing directories named after the layers (case-insensitive). .NET
  projects map as follows: the root name is the longest common dot-separated prefix of the project
  names that contain a layer segment, cut before the first segment that names a layer
  (`Company.App` for `Company.App.Domain` and `Company.App.Api`; `App` for `App.Domain` and
  `App.Domain.Interfaces`). The layer is the first layer-naming segment after that root (segment 0
  for an unprefixed name such as `Domain`): `Domain`, `Application`, `Infrastructure`, or
  `Api|Web|Presentation|Interfaces` for interfaces, so `App.Domain.Interfaces` is a domain project.
  Otherwise the stack standard is used and marked suggested: python `src/<pkg>/<layer>` or
  `<pkg>/<layer>` when a package dir exists, else `app/<layer>`; typescript `src/<layer>`; dotnet
  `src/<Name>.<Layer>` with interfaces mapped to `Api`.
- For suggestions, `<Name>` for .NET standards is the base name of the first `*.sln`/`*.slnx` at the
  root (`LC_ALL=C` order), else the root directory's base name. Each dot segment is converted to
  PascalCase separately (split on `-`, `_` and spaces, capitalise each part), so `Company.App` stays
  `Company.App` and `my-repo` becomes `MyRepo`. A segment that starts with a digit gets the prefix
  `N` (`2fa` becomes `N2fa`), so suggested dirs conform to the PascalCase dir style.
- **Naming detection** (file and dir separately): consider exactly the names `layout/naming` would
  check, that is the stack's source and test files inside its source root after `exclude` (file
  names by the first-dot rule, directory components split on `.`). Count only names that are not
  exempt and that match exactly one of the four styles (ambiguous names such as `utils` and exempt
  names are not counted). If at least 5 names are counted and one style has at least 80% of them,
  record it `# detected`; otherwise (fewer than 5, no style at 80%, or a tie) record the stack
  standard `# suggested`: python snake_case file and dir; typescript kebab-case file and dir; dotnet
  PascalCase file and dir.
- **Test-location detection**: a test file is one matching the stack's test-file convention (python
  `test_*.py`, `*_test.py`; typescript `*.test.ts`, `*.test.tsx`, `*.spec.ts`, `*.spec.tsx`; dotnet
  any `*.cs` under a path component ending `.Tests`). The candidate patterns, in this order: python
  `tests/`, `test/`, colocated (`test_*.py` + `*_test.py`); typescript `**/__tests__/`, `tests/`,
  `test/`, colocated (`*.test.ts` + `*.test.tsx`, plus `*.spec.ts` + `*.spec.tsx` when spec files
  exist); dotnet `tests/*.Tests/`, `test/*.Tests/`, `src/*.Tests/`. A candidate covers a test file
  exactly when its pattern matches that file under the glob rules above (so `tests/*.Tests/` does
  not cover `tests/Integration/App.Tests/X.cs`); colocated covers test files no directory candidate
  covers. The first candidate covering at least 80% of at least 1 test files is recorded
  `# detected` (colocated writes its file globs as `tests` lines). With no test files or no
  candidate at 80% the standard is recorded `# suggested`: python `tests/`; typescript `*.test.ts`
  and `*.test.tsx`; dotnet `tests/*.Tests/`.

## 11. Layout rules

The `layout` unit prints section 4 lines and exits per section 3 (0 clean, 2 violations).

- `layout/missing-layer`: `design/layout.txt:<n> layout/missing-layer <stack> <layer> <dir>` when a
  declared `<dir>` does not exist (closure and full only).
- `layout/misplaced`: `<path>:1 layout/misplaced <stack> source file outside every <stack> layer`
  for a source file (by `source` extension) that lies inside the stack's source root but under no
  `layer` dir of that stack, is not a test, and is not excluded. A test is a file matching a
  `tests` pattern or the stack's test-file convention (section 10); a convention test outside every
  `tests` pattern is reported only as `layout/test-location`.
  - The source root is the longest common parent directory of the stack's `layer` dirs (for example
    `src/app/` for `src/app/domain` ... `src/app/interfaces`). With a single `layer` dir it is that
    dir's parent. With layer dirs in several contexts such as `src/orders/domain` and
    `src/billing/domain` it is `src/`. When the longest common parent is the repository root (for
    example top-level `domain/` and `application/`), `layout/misplaced` checks no file for that
    stack; `layout/naming` still applies only to files inside layer dirs, and `layout/test-location`
    still applies to every convention test file outside the `tests` patterns.
  - Never `misplaced`: files whose directory is the source root or an ancestor directory of any
    `layer` dir (entrypoints and package markers such as `src/app/__init__.py`,
    `src/orders/__init__.py`, `index.ts`, `main.py`, `Program.cs`), and every file outside the source
    root (`scripts/`, `tools/`, repo-root configs). The default `exclude` globs written by detect
    also cover tool configs: `*.config.*`, `conftest.py`, `setup.py`, `*.d.ts`.
- `layout/naming`: `<path>:1 layout/naming <stack> file|dir <name> is not <style>` for source and
  test files of the stack inside its source root.
  - The checked file name is the base name up to its first `.` (so `user.service.ts`, `foo.test.ts`,
    `foo.spec.ts` check `user`, `foo`, `foo`). Each directory component between the source root and
    the file is checked by splitting on `.` and checking every segment (so `App.Domain` checks `App`
    and `Domain`); the rule is the same for every stack.
  - Exempt names are tested on the original name, before any stripping: empty, matching
    `^_*[0-9]*_*$`, or dunder `^__[a-z0-9_]+__$` (for example `__init__`, `__tests__`). For a
    non-exempt name, leading `_` characters are stripped only for the style match (PEP 8 private
    modules such as `_compat` check `compat`).
  - Style regexes (POSIX ERE, ASCII): `snake_case` `^[a-z][a-z0-9]*(_[a-z0-9]+)*$`; `kebab-case`
    `^[a-z][a-z0-9]*(-[a-z0-9]+)*$`; `camelCase` `^[a-z][a-z0-9]*([A-Z][a-z0-9]*)*$`; `PascalCase`
    `^[A-Z][a-z0-9]*([A-Z][a-z0-9]*)*$`. A name matching its stack's style conforms; a single
    lowercase word (`utils`) matches snake_case, kebab-case and camelCase and so conforms to each.
- `layout/test-location`:
  `<path>:1 layout/test-location <stack> test file outside the declared test locations` for a file
  that looks like a test by stack convention (python `test_*.py`/`*_test.py`; typescript
  `*.test.ts(x)`/`*.spec.ts(x)`; dotnet any `*.cs` under a path component ending `.Tests`) but
  matches no `tests` pattern.
