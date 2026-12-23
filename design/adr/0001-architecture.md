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
- Make I/O explicit with `Protocol` ports in `application/ports.py`. Infrastructure implements them;
  tests use fakes instead of monkeypatching modules. As built (2026-12-23) this is one coarse
  `Backend` port (registry, scan, rescan, root sizes, running apps, clean, restore) plus
  `ConfigStore` and `RegistryView`, not eight fine-grained ports: the session needs whole use cases
  from the system, and one fake backend keeps the tests short.

Rejected:

- *Keep `core/` + `ui/` as is*: works today, but every feature (the help system included) lands next
  to I/O or inside `MainWindow`, and the workflow stays untestable without a display.
- *Hexagonal with a package per adapter, or plugins*: more ceremony than one maintainer needs; the
  JSON cleaner registry already gives the extensibility that matters.
- *Split the scanner or deleter into a separate service or D-Bus daemon*: no evidence. Revisit only
  if a non-GTK front end or scheduled background cleaning is planned.

## Layout (as built, 2026-12-23)

```text
headroom/
  __main__.py, i18n.py   entry point; gettext shared kernel (importable from every layer)
  domain/          pure rules and data: no GTK, no subprocess, no writes
    models.py, ratings.py, planner.py, parsers.py, command_specs.py, errors.py, help.py
    paths.py         SafetyPolicy, allow/deny rules, XDG paths (read-only path resolution)
  application/     use cases; imports domain only
    ports.py         Backend, ConfigStore, RegistryView
    session.py       CleanSession: scan, select, plan, guard, clean, rescan, undo (out of the window)
  infrastructure/  adapters to the OS; implements application ports
    backend.py       SystemBackend
    scanner.py, selectors.py, largefiles.py, registry.py, deleter.py, commands.py, privileged.py,
    procs.py, trash.py, log.py, config.py, disk.py
  interfaces/      entry points; may import everything above
    app.py           composition root: SystemBackend -> MainWindow -> CleanSession
    gtk/             the GTK views (the window binds widgets to the session)
helper/headroom-helper   separate deployable; imports nothing from headroom
```

Deviations from the proposal, and why:

- **`paths.py` stays whole in `domain/`** instead of a pure `policy.py` plus `infrastructure/xdg.py`.
  `SafetyPolicy` must resolve real paths (`realpath`, `ismount`, `lstat`) to decide anything; a port in
  front of those calls would add indirection to the most safety-critical code for no gain. `domain`
  is therefore defined as *no GTK, no subprocess, no writes*, with read-only path resolution allowed.
  Only `disk_usage` (statvfs) moved out, to `infrastructure/disk.py`.
- **Module names are kept** (`paths`, not `policy`), so history and muscle memory survive the move.
- **The finders (Downloads, large files, project junk) are not yet use cases.** `largefiles_view` still
  calls `infrastructure.largefiles` and `scanner` directly, which the layer rule allows for
  `interfaces`. Moving them behind the session is follow-up work, worth doing when a second front end
  appears.

## Bounded contexts

One product context (disk cleaning). The help system and the cleaner registry are modules, not
contexts.

| Context | Responsibility | Public API (the only thing others may use) |
| --- | --- | --- |
| cleaning | Find reclaimable data and remove it safely | `headroom.application` (CleanSession, ports) and `headroom.domain` types |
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
| Layer import direction | import-linter `layers` contract (`headroom.infrastructure : headroom.interfaces`, `headroom.application`, `headroom.domain`); kept with no `ignore_imports` | `.importlinter` |
| No GI and no subprocess in domain and application | import-linter `forbidden` contracts on `gi` and `subprocess` (`include_external_packages = True`) | `.importlinter` |
| Helper imports only stdlib | existing `test_helper_is_stdlib_only` | `tests/test_helper.py` |
| App and helper agree on action IDs and limits | every registry root action id and parameter is accepted by the helper, the default plan validates, and preference bounds lie inside the helper's limits | `tests/test_helper_contract.py` |
| Clean workflow without a display | `CleanSession` against a fake `Backend` | `tests/test_session.py` |
| Types | pyright `basic` for the whole package, `strict` for `domain/` and `application/` | `pyproject.toml [tool.pyright]` |
| Lint and naming | ruff `E F W I B UP SIM N` (SIM105, SIM108, N818 ignored: explicit try/except stays on delete paths and in the helper; exception names predate the rule) | `pyproject.toml [tool.ruff]` |
| File layout and naming | software-design layout unit | `design/layout.txt` |
| Dead code | vulture, confidence 80 | gate `full` scope |

## Migration (done 2026-12-23)

1. Gates installed: pyright, ruff `SIM` and `N`, import-linter, vulture, `design/layout.txt`;
   `make design`, a CI step and a Claude Code Stop hook run them. The type errors pyright found
   were fixed rather than baselined.
2. Modules moved into the four layers in one step; the import-linter contracts were kept from the
   start, so no `ignore_imports` ratchet was needed.
3. `application/session.py` extracted from the window behind the `Backend` port, with plain-pytest
   tests for the whole flow.

## Consequences

- Easier: testing the clean workflow without a display; adding a front end (CLI, D-Bus, tray);
  reasoning about where a safety rule lives; reviewing changes to the helper.
- Harder: more modules and one level of indirection (ports); a one-time move that touches most
  imports and `debian/install` / `Makefile` / `scripts/build-deb.sh` paths (those copy the whole
  `headroom/` tree, so only imports change).
- Follow-up: move the finders behind the session; put the gate tools on the developer PATH (they
  live in `.venv/bin` after `make venv`) so the Claude Code Stop hook runs instead of reporting
  `skipped`.
