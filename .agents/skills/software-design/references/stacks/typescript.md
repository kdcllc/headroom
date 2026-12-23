# TypeScript stack reference

Adapter: `scripts/stacks/typescript.sh`. Templates: `assets/templates/typescript/` (installed only when
the config is absent). Tools run from the project's `node_modules/.bin` through the package manager
found by lockfile (`pnpm-lock.yaml` pnpm, `yarn.lock` yarn, `bun.lock`/`bun.lockb` bun, else npm via
`npx --no-install`); nothing is ever downloaded. A missing tool makes the adapter return 1 with one
stderr line (`biome not found (install it as a devDependency)`), which the gate turns into a skip
notice or exit 1 per contract section 3. Node or the runner missing from `PATH` returns 1
(`node not found (install Node.js)`, or `<runner> not found (install <runner>)` when node exists but the runner
does not); a tool that exits non-zero without diagnostics returns 1 (`biome failed to run`).
Known limitation: Yarn PnP has no `node_modules/.bin`, so every
tool is reported as not found; use `nodeLinker: node-modules` for the gate. Prefer what the repo already
uses: the adapter detects an existing config and never adds a second tool.

## Format and lint

- `biome check --write` (fix) and `biome check --reporter=github --max-diagnostics=none` (check) when
  `biome.json`/`biome.jsonc` exists, or when nothing is configured (template `biome.json`).
- ESLint is used when `eslint.config.*`/`.eslintrc*` exists (`eslint --fix`; check with
  `-f stylish`); Prettier when `.prettierrc*`/`prettier.config.*` exists (`--write`; check with
  `--check`). Both run when both are configured. Biome wins when its config exists.
- `check_file` formats and lints only the named files and filters `tsc` output to them.
- Identifier naming: the template `biome.json` enables `style/useNamingConvention` at error level with
  default options (camelCase, PascalCase, CONSTANT_CASE; kebab-case file names are a layout concern, not
  checked here). The defaults also flag snake_case object and interface properties and CONSTANT_CASE
  enum members. The gate's fix step (`biome check --write`) auto-renames non-exported locals, so only
  exported and global names are reported. Existing violations are baselined through the shared baseline (contract section 7):
  the biome fingerprints in `design/baseline/` hold them, so only new violations fail.
- Invariant 13 (no direct clock call in domain code): Biome has no per-call ban; with ESLint add
  `no-restricted-properties` for `Date.now`. Invariant 14: `noUselessCatch` and `noUnsafeFinally`
  (Biome, on by default) plus review.

## Types

- `tsc --noEmit -p tsconfig.json --pretty false`; lines `path(l,c): error TSnnnn: msg` become
  `path:l TSnnnn msg`. Skipped when there is no `tsconfig.json`.
- Template `tsconfig.strict.json` sets `strict`, `noUncheckedIndexedAccess`,
  `exactOptionalPropertyTypes`; extend it: `"extends": "./tsconfig.strict.json"`.
- Invariants 6 and 7: use closed unions and branded ids; parse external input (zod, valibot) before it
  reaches the domain. Project references (`tsc -b`) are not run by the adapter.

## Architecture fitness

- `depcruise src -c .dependency-cruiser.cjs -T err`, run in `closure` and `full` when a
  `.dependency-cruiser.{cjs,js,mjs,json}` exists. Template rules: `no-circular`,
  `domain-not-to-outer-layers` (domain imports no application, infrastructure or interfaces code) and
  `application-not-to-adapters` (application imports only domain). Together they encode the 4-layer
  rule (contract section 10): infrastructure and interfaces may import application, domain and each
  other, so there is no rule between the two adapters. Rename the `^src/...` paths to the repo's layers; a rule per bounded
  context (`from: ^src/billing`, `to: ^src/shipping`) covers invariant 3 together with the ADR.
- dependency-cruiser needs `typescript` below 7 (pin `typescript@5` as a devDependency until it supports 7).
- Output line: `from-path:1 rule-name from → to` (depcruise reports no line numbers, so line is 1).
- Native ratchet: `depcruise src -c .dependency-cruiser.cjs --baseline` writes
  `.dependency-cruiser-known-violations.json`; the adapter passes it as `--ignore-known`, so only new
  violations fail. Refresh with `--baseline --baseline-mode shrink-only` (drops fixed entries, never adds
  new ones). Commit the file; it is the stack-native twin of `design/baseline/` (contract section 7).
- Fingerprints (section 7) cover biome|eslint, tsc, depcruise and knip; rules and messages are
  normalized, line numbers dropped, so inserting a line above a violation does not change it.

## Dead code

- `knip --no-progress --reporter compact --include files,exports,types,duplicates`, in `full` and in
  fingerprints only. Dependency findings are excluded on purpose (the gate's own devDependencies would
  show up as unused). Template `knip.json` sets `entry`/`project`; adjust `entry` to the real entry
  points or every file is reported unused. knip 5 and dependency-cruiser need `typescript` below 7; pin
  `typescript@5` as a devDependency until they support 7. On a crash the adapter returns 1
  (`knip failed to run`), never a violation.
- Skipped tests (`.skip`, `.only`, `fit`, `xit`) are caught by the diff guard (see Cross-cutting).

## Mutation

Opt-in, off by default. Only `gate --scope full` with `SD_MUTATION=1` calls `sd_typescript_mutation`:
`stryker run --incremental --mutate "<changed non-test files, comma-joined>" --reporters clear-text`.
The changed files come from `SD_CHANGED_FILES` (else `git diff --name-only HEAD`). Surviving and
no-coverage mutants become `path:line stryker-survived <mutator>` lines (exit 2). No changed source
file: exit 0. `@stryker-mutator/core` missing: return 1. Needs a `stryker.config.*` with a
`testRunner` (`vitest` or `jest`); the adapter does not create one. `.stryker-tmp/` and
`reports/` belong in `.gitignore`; the incremental file (`reports/stryker-incremental.json` by
default) is what makes later runs fast.

## Property / stateful

Deferred (not gated). Use `fast-check` with the repo's runner for idempotency and ordering
properties (invariant 10); `fc.commands` for stateful models. Keep properties next to the unit
tests; they run in the affected-tests step like any other test.

## Contracts

Deferred (not gated). Consumer-driven contracts with Pact JS, or schema-first checks:
`oasdiff breaking` on the OpenAPI document, `buf breaking` for protobuf (invariant 11). Wire the
command into CI, not the gate.

## Formal

Out of the TypeScript adapter's scope. For state machines with approval or tenant rules
(invariant 12) write a TLA+ or Alloy model outside the repo's build and link it from the ADR;
XState's `@xstate/graph` can enumerate reachable states for a cheaper check.

## Runtime

Invariants 8 and 9 are enforced in code, not by the adapter: fail closed in authorization middleware,
set the tenant once per request (AsyncLocalStorage) and read it in the data layer. Tests inject a
fake clock (`vi.useFakeTimers`, `jest.useFakeTimers`).

## Cross-cutting checks

- Affected tests run in `closure` by what the repo has installed: `nx affected -t test` (nx.json),
  `turbo run test --filter=...[origin/HEAD]` (turbo.json), else `vitest related --run <files>`, else
  `jest --findRelatedTests --passWithNoTests <files>`. A failure emits `path:1 tests <line>`.
- Diff guard (`scripts/diff-guard.sh`) flags removed assertions and added `.skip`/`.only`.
- Secrets and raw SQL: gitleaks and semgrep run outside this adapter (invariant 16).
- Codemods for repeated fixes: `jscodeshift` (or `ast-grep`) scripts committed under `design/` notes,
  run once and reviewed as a diff; never run from the gate.
- Hooks: `lefthook-typescript.yml` (pre-commit biome and tsc) and
  `.github/workflows/software-design-typescript.yml` are fragments to merge, not replace. Install renders the gate path into the CI fragment.
- Tools preflight should check: `npx` only is checked today (`preflight.sh:46`); follow-up: warn
  when `node_modules/.bin/{tsc,biome}` is absent.

## Verified

Checked 2026-12-16 against each installed tool's `--help` and a run in the scratch fixture. Context7
was not used and no vendor page was fetched; doc pages are named for the reader. Rows marked
unverified were never run or read against current docs.

| Tool | Version or doc page | Flags | Checked |
| --- | --- | --- | --- |
| typescript | 5.9.3 (`--help`, fixture run) | `--noEmit -p --pretty false`; `strict`, `noUncheckedIndexedAccess` | 2026-12-16 |
| biome | 2.6.11 (`--help`, fixture run) | `check --write`, `--reporter=github`, `--max-diagnostics=none`, `--colors=off` | 2026-12-16 |
| biome `style/useNamingConvention` | 2.6.11 (`biome lint` on the template, fixture run) | `linter.rules.style.useNamingConvention: "error"`; reports `Bad_Name`, `class lowercase` | 2026-12-17 |
| dependency-cruiser layer rules | 18.9.1 (fixture run, 4 layer dirs) | the three template rules fail domain to outer layers and application to adapters; adapter to adapter passes | 2026-12-17 |
| dependency-cruiser | 18.9.1 (`--help`, fixture run) | `-c`, `-T err`, `--baseline`, `--baseline-mode shrink-only`, `--ignore-known` | 2026-12-16 |
| knip | 5.88.1 (`--help`, fixture run) | `--no-progress`, `--reporter compact`, `--include files,exports,types,duplicates` | 2026-12-16 |
| StrykerJS | 10.1.1 (`--help`; a stub `npx` ran, the real tool did not) | `run --incremental --mutate --reporters`; the clear-text parse was written from the source and docs only, never run | 2026-12-16 |
| eslint, prettier, vitest, jest | unverified (not installed, docs not fetched) | `eslint --fix -f stylish`, `prettier --write/--check`, `vitest related --run`, `jest --findRelatedTests` | unverified |
| nx, turbo | unverified (not installed, docs not fetched) | `nx affected -t test`, `turbo run test --filter=...[origin/HEAD]` | unverified |
| pnpm, yarn, bun | unverified (not installed, docs not fetched) | `pnpm exec`, `yarn run`, `bunx --no-install` | unverified |
