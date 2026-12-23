# ADR 0001: Architecture style

- Status: accepted
- Date: 2026-12-23
- Hosting: on-prem (desktop app shipped as a `.deb` for Ubuntu 22.04, plus a root helper run by `pkexec`)

## Context

- Headroom is one desktop process (GTK 4.6 / libadwaita 1.1, Python 3.10, stdlib + GI only) and one
  privileged helper (`helper/headroom-helper`, stdlib only, root via polkit). One maintainer; no
  scaling needs; releases ship as one `.deb`.
- The product's value is **safety**: allow-list and deny-list, no symlink following, re-validation
  at delete time, a helper that accepts only fixed action IDs. Those rules must stay testable without
  GTK, root or a real home directory.
- Current state (import scan, 2026-12-23):
  - `headroom/core/` (17 modules) is already toolkit-free except a lazy `Gio` import in `trash.py`.
    It mixes pure logic (`models`, `parsers`, `planner`, `help`, the policy half of `paths`) with I/O
    (`scanner`, `deleter`, `commands`, `privileged`, `procs`, `trash`, `log`, `config`, `registry`,
    `largefiles`, `selectors`). Nothing marks which is which, so I/O spreads into "core" freely.
  - `headroom/ui/window.py` is 820 lines and ~60 methods. Besides building widgets it owns the whole
    clean session: thread pool and worker budget, scan orchestration, plan building, the running-app
    guard, the clean run, the Trash fallback, rescans and Undo. That workflow is the most important
    behaviour in the app and today it is testable only through GTK under Xvfb.
  - `ui/*` → `ui.window` imports are `TYPE_CHECKING`-only, so there is no runtime cycle.
  - App and helper agree on action IDs and limits only by convention plus tests.
- No type checker runs (pyright is not installed); ruff is clean.

## Decision

**Modular monolith with four layers inside the `headroom` package, plus the helper as a separate,
security-isolated deployable.**

- One process and one package stay right: there is no team or scaling evidence for anything else.
- The helper stays a separate deployable. This is the "security isolation" deviation from
  `architecture-styles.md`: it runs as root, so it must import nothing from `headroom` and stay
  stdlib-only and small.
- The highest-value change is to **move the clean-session workflow out of `MainWindow` into a
  toolkit-free application service**. The window then only binds widgets to session state and
  events. Scan → select → preview → confirm → clean → result → undo becomes plain-pytest testable,
  and a future CLI or D-Bus front end could reuse it.
- Make I/O explicit with small `Protocol` ports in `application/ports.py` (file system, command
  runner, privileged runner, process table, trash, clock, log sink, config store). Infrastructure
  implements them; tests use fakes instead of monkeypatching modules.

Rejected:

- *Keep `core/` + `ui/` as is*: works today, but every feature (the help system included) lands next
  to I/O or inside `MainWindow`, and the workflow stays untestable without a display.
- *Hexagonal with a package per adapter, or plugins*: more ceremony than one maintainer needs; the
  JSON cleaner registry already gives the extensibility that matters.
- *Split the scanner or deleter into a separate service or D-Bus daemon*: no evidence. Revisit only
  if a non-GTK front end or scheduled background cleaning is planned.

## Target layout

```text
headroom/
  domain/          pure rules and data, stdlib only, no syscalls
    models.py        (from core/models.py)
    policy.py        SafetyPolicy, Verdict, allow/deny rules (pure half of core/paths.py)
    planner.py       selection -> CleanPlan, preview rows
    parsers.py       snap / apt / journalctl / docker / flatpak output parsing
    ratings.py       pre-selection and confirmation-level rules (today spread across ui/)
    help.py          help topics and shortcuts (from core/help.py)
  application/     use cases; imports domain only
    ports.py         Protocols: FileSystem, CommandRunner, PrivilegedRunner, ProcessTable,
                     TrashBin, Clock, LogSink, ConfigStore
    session.py       CleanSession: scan, select, plan, guard, clean, rescan, undo (out of ui/window.py)
    finders.py       downloads / large files / project junk use cases
  infrastructure/  adapters to the OS; implements application ports
    fs.py            fd-based delete/trash/truncate, du-style sizing (from deleter + scanner)
    scanner.py, selectors.py, largefiles.py
    registry.py      JSON cleaner loading and validation
    commands.py, privileged.py, procs.py, trash.py, log.py, config.py, xdg.py (I/O half of paths.py)
  interfaces/      entry points; may import everything above
    gtk/             today's ui/* (window shrinks to view binding)
    app.py, __main__.py   composition root: build adapters, inject into CleanSession
  i18n.py          shared kernel (gettext only), importable from every layer
helper/headroom-helper   separate deployable; imports nothing from headroom
```

## Bounded contexts

One product context (disk cleaning). The help system and the cleaner registry are modules, not
contexts.

| Context | Responsibility | Public API (the only thing others may use) |
| --- | --- | --- |
| cleaning | Find reclaimable data and remove it safely | `headroom.application` (CleanSession, finders) and `headroom.domain` types |
| privileged helper | Run fixed root actions after one polkit prompt | the JSON action protocol (`{"actions":[{"id":…}]}`), checked by a shared contract test |

## Allowed dependencies

- `interfaces` -> `application`, `domain`, `infrastructure` (composition root only)
- `infrastructure` -> `application` (ports), `domain`
- `application` -> `domain`
- `domain` -> nothing in `headroom` except `i18n`
- `gi` (GTK, Adw, GLib, Gio) only in `interfaces` and `infrastructure.trash`
- `helper/` -> stdlib only

Everything not listed is forbidden.

## Fitness functions

| Rule | Tool | Config path |
| --- | --- | --- |
| Layer import direction | import-linter `layers` contract (`headroom.interfaces : headroom.infrastructure`, `headroom.application`, `headroom.domain`), existing violations in `ignore_imports` with `unmatched_ignore_imports_alerting = error` | `.importlinter` |
| No GI in domain and application | import-linter `forbidden` contract on `gi` (`include_external_packages = True`) | `.importlinter` |
| Helper imports only stdlib | existing `test_helper_is_stdlib_only` | `tests/test_helper.py` |
| App and helper agree on action IDs and limits | **to add**: a contract test asserting every registry `root_actions` id is a key of `helper.ACTIONS`, with matching argument bounds | `tests/test_helper_contract.py` |
| Types | pyright `basic` for the whole package, `strict` for `domain/` and `application/` | `pyproject.toml [tool.pyright]` |
| Lint and naming | ruff `E F I B UP SIM N` | `pyproject.toml [tool.ruff]` |
| File layout and naming | software-design layout unit | `design/layout.txt` |
| Dead code | vulture, confidence 80 | gate `full` scope |

## Migration (incremental, each step ships green)

1. Install the gates and baseline today's state: pyright, ruff `N`, and import-linter, with current
   violations listed. Nothing moves yet.
2. Extract `application/session.py` from `ui/window.py` behind ports, with plain-pytest tests for
   the whole flow. This is the step that pays for the rest.
3. Split `core/paths.py` into `domain/policy.py` and `infrastructure/xdg.py`; move `models`,
   `planner`, `parsers` and `help` to `domain/`.
4. Move the remaining I/O modules to `infrastructure/`; rename `ui/` to `interfaces/gtk/`.
5. Each move removes its `ignore_imports` entries; when the list is empty, the contract is fully
   enforced.

## Consequences

- Easier: testing the clean workflow without a display; adding a front end (CLI, D-Bus, tray);
  reasoning about where a safety rule lives; reviewing changes to the helper.
- Harder: more modules and one level of indirection (ports); a one-time move that touches most
  imports and `debian/install` / `Makefile` / `scripts/build-deb.sh` paths (those copy the whole
  `headroom/` tree, so only imports change).
- Follow-up: install pyright and import-linter (see `scripts/preflight.sh`), update README
  "Architecture", and point `design/layout.txt` at the real layer directories as they appear.
