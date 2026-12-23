# Python stack

Adapter: `scripts/stacks/python.sh`. Templates: `assets/templates/python/` (installed only when the
target file is absent; otherwise the installer prints `merge:`). Required tools are exactly `python3`,
`ruff`, `pyright` (the same as `scripts/preflight.sh`). Any other unit that has work to do and lacks its
tool returns 1 with one stderr line `<tool> not found` (infra, contract section 3: the claude, cursor and
copilot harnesses turn it into exit 0 plus one `skipped python: <tool> not found` notice; git and none exit 1).
Work to do means: `lint-imports` when an architecture contract exists, `vulture` in `full` when `.py` files
exist, `pytest` in `closure` when test files exist, `mutmut` when mutation is requested. A unit with nothing
to do is skipped silently.

Existing config wins: `mypy` is used instead of pyright only when mypy is configured, pyright is not, and
mypy is installed; `black` / `flake8` replace ruff only when configured and ruff is not. Templates never
override an existing config.

## Format and lint

`ruff format` then `ruff check --fix` run in `sd_python_fix` on the in-scope `.py` files only (no paths,
i.e. `full` scope, rewrites nothing). Checks use `ruff check --no-fix --output-format concise`, converted to
`path:line rule message`. Config: `[tool.ruff]` in `pyproject.toml`. The template selects `E F I B UP SIM N`;
`N` (pep8-naming) enforces identifier naming (snake_case functions, CapWords classes). An existing project
that already violates `N` baselines those findings with the shared baseline (`design/baseline/`, contract
section 7) so only new ones fail.

## Types

`pyright <files>` for `file` scope; `closure` adds the files that import a changed module (grep on the module
name, approximate, capped at 200). `full` runs pyright on the whole project config. Only `error` diagnostics
count. Strict mode comes from `[tool.pyright] typeCheckingMode = "strict"` in the template.

## Architecture fitness

`lint-imports --no-cache` (import-linter) in `closure` and `full`, when `.importlinter`, `setup.cfg`
`[importlinter]` or `[tool.importlinter]` exists. The template `.importlinter` is a `layers` contract that
encodes the 4-layer rule (contract section 10): `app.infrastructure : app.interfaces` over `app.application`
over `app.domain`. `domain` imports no other layer and `application` imports only `domain`. The `:` makes
`infrastructure` and `interfaces` non-independent siblings: both may import `application`, `domain` and each
other (verified with import-linter 2.18; earlier versions unverified). Rename `app` and the layer names to the layout in use (a `src/` layout
needs only the package name; the adapter puts `src` on `PYTHONPATH`). A violation prints as
`path:line import-linter a -> b breaks contract: <contract name>`, with the path of the importing module.

Ratchet. List every existing violation under the contract's `ignore_imports` (`a.b -> c.d`); only new
ones fail. `unmatched_ignore_imports_alerting = error` makes a listed import that no longer exists fail the
run, so the list only shrinks. This is the native ratchet for architecture; ruff, pyright and vulture use
the shared baseline (`design/baseline/`, contract section 7).

Fingerprints (`sd_python_fingerprints`) are `tool|rule|path|message` for `ruff`, `pyright` (or `mypy`),
`import-linter` and `vulture`, sorted and unique; line numbers are dropped, so inserting a line does not
change them.

## Dead code

`vulture --min-confidence 80` over every tracked `.py` file in `full` scope, unless `[tool.vulture]` is
configured (then its settings apply). Missing `vulture` returns 1. Public API and framework hooks
produce false positives at 60%, which is why the default threshold is 80.

## Mutation

Opt-in: `gate` calls `sd_python_mutation` only under `--scope full` with `SD_MUTATION=1` (default off).
For each changed non-test `.py` file it runs `mutmut run "<dotted.module>*"` and reports surviving mutants
from `mutmut results` as `path:1 mutmut surviving mutant <name>`. mutmut 3 needs `source_paths` in config
(commented hint in the template pyproject) and writes a `mutants/` directory; gitignore it. `mutmut` missing
returns 1.

## Property / stateful

Deferred. Hypothesis (`@given`, `RuleBasedStateMachine`) belongs in the test suite, not the gate. Add it for
money, ordering and state-machine invariants named in `design/adr/`.

## Contracts

Deferred. OpenAPI or JSON Schema checked with Schemathesis, or Pact for consumer contracts, run in CI, not in
the hook gate.

## Formal

Deferred. TLA+ or an exhaustive Python explorer for 10 to 15 state machines; z3-solver for permission and
tenant predicates. Not part of the gate.

## Runtime

Deferred. Assertions in dev and test builds, tenant scope on the DB session, fake clock. Not part of the gate.

## Cross-cutting checks

Handled outside this adapter: `diff-guard.sh` (deleted assertions, `.skip`), gitleaks for secrets, semgrep for
raw SQL. Affected tests (`closure`): `pytest --testmon` when `pytest-testmon` is installed, else `pytest` on
the test files that import a changed module (approximate: a name match, so it can miss indirect users).
Failures print as `path:1 pytest <test> failed: <message>`; a collection error prints its first `E` reason line.
pytest-testmon writes `.testmondata` and pytest writes `__pycache__`; gitignore them:

```gitignore
.testmondata*
__pycache__/
mutants/
```
Codemods: use `libcst` for large refactors,
then rerun the gate.

## Verified

Checked 2026-12-16. Context7 `import-linter` docs; the Context7 quota ran out, so the other rows come from
vendor pages and each tool's own `--help` at the installed version.

| Tool | Version / doc page | Flags | Date |
| --- | --- | --- | --- |
| ruff | 0.17.7, `ruff check --help` | `check --no-fix --output-format concise --force-exclude`, `check --fix --quiet`, `format` | 2026-12-16 |
| pyright | 1.1.414, microsoft/pyright docs/command-line.md | files override config, exit 0/1 = clean/errors, 2+ fatal | 2026-12-16 |
| import-linter (docs) | 2.17, Context7 `/import-linter/import-linter` layers.md | `lint-imports --no-cache`, `ignore_imports`, `unmatched_ignore_imports_alerting` | 2026-12-16 |
| import-linter (sibling layers, scratch run) | 2.18, run against a scratch project | `layers =` entry `a : b` (non-independent siblings), `lint-imports --no-cache` | 2026-12-17 |
| ruff (pep8-naming) | 0.17.7, `ruff check` on a scratch file | `select` rule `N` (N801, N802) | 2026-12-17 |
| vulture | 2.16, `vulture --help` | `--min-confidence 80` | 2026-12-16 |
| pytest-testmon | 2.4.2, `pytest --help` | `--testmon`, with `-q --tb=line -rfE -p no:cacheprovider` | 2026-12-16 |
| mutmut | 3.10.0, boxed/mutmut README | `mutmut run "<module>*"`, `mutmut results`, `source_paths` | 2026-12-16 |
| mypy | 2.5.0, `mypy --help` | `--strict --no-error-summary --no-pretty --hide-error-context` | 2026-12-16 |
| black | 26.12.0, black.readthedocs.io usage_and_configuration/the_basics | `-q` / `--quiet` | 2026-12-16 |
| flake8 | flake8.pycqa.org user/options (installed version not checked) | default format `path:row:col: code text`, non-zero exit on errors | 2026-12-16 |

The workflow template pins the same action majors as this repository's CI workflow (checked 2026-12-17). Install renders the gate path into the fragment (`.github/workflows/software-design-python.yml`), so it runs the gate wherever the skill is vendored.
