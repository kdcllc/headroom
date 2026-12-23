# Design invariants

Stack-neutral invariants stated as checks. Each names the layer that enforces it and the section of
`references/stacks/<lang>.md` (load only the detected stack) that maps it to a tool. An invariant with
no mechanism is not an invariant; do not add one without a row here.

Layers used: L1 format and lint, L2 types, L3 architecture fitness and tests, L4 formal model,
L5 runtime assertions. Review (L7) is not an enforcer.

| # | Invariant | Layer | Stack-reference section |
| --- | --- | --- | --- |
| 1 | The domain does not import infrastructure, frameworks or SDKs. | L3 | `## Architecture fitness` |
| 2 | Dependencies point inward only: domain imports no layer, application imports only domain; infrastructure and interfaces may import application, domain and each other. | L3 | `## Architecture fitness` |
| 3 | No cross-context import that is not allowed by the ADR (`design/adr/`) and the stack-native config. | L3 | `## Architecture fitness` |
| 4 | Every new public behaviour has a test that fails without the change. | L3 | `## Mutation` (diff-scoped) |
| 5 | A deleted or weakened assertion in a diff is flagged. | L3 | `## Cross-cutting checks` (diff guard) |
| 6 | Illegal states are unrepresentable: closed unions, non-nullable by default, no stringly typed ids. | L2 | `## Types` |
| 7 | Parse at the boundary: external input becomes a typed value before it reaches the domain. | L2 | `## Types` |
| 8 | Write paths fail closed: an unknown, missing or errored check denies. | L5 | `## Runtime` |
| 9 | Every query and write is scoped to the caller's tenant; the scope is set once per session, not per call. | L5 | `## Runtime` |
| 10 | Retried operations are idempotent, and the property holds for any input order. | L3 | `## Property / stateful` |
| 11 | Consumer and provider agree on every external contract; a breaking change fails the build. | L3 | `## Contracts` |
| 12 | State machines with approval, tenant or role rules have no reachable bad state. | L4 | `## Formal` |
| 13 | No direct wall-clock call in domain code; time comes from an injected clock (L3 secondary: tests inject a fake clock). | L1 | `## Format and lint` (lint ban on direct clock calls) |
| 14 | No catch-and-continue on a write path; errors propagate or are handled explicitly. | L1 | `## Format and lint` |
| 15 | No dead code, unused imports or skipped (`.skip`, `.only`) tests. | L1 | `## Dead code` and `## Cross-cutting checks` |
| 16 | No secrets, raw SQL strings or live API calls without an explicit version or config. | L1 | `## Cross-cutting checks` (gitleaks, semgrep) |
| 17 | Brownfield: existing violations are baselined; only new ones fail and counts only fall. | L3 | contract section 7 (`design/baseline/`) |
| 18 | Files sit in their declared layer: a source file inside the source root is under a `layer` dir of `design/layout.txt` (`layout/misplaced`, `layout/missing-layer`). | L3 | contract section 11 (layout unit) |
| 19 | File and directory names follow the recorded style (`layout/naming`); identifiers follow the stack linter's naming rules. | L1 (identifiers), L3 (layout unit, file and dir names) | `## Format and lint` (identifiers) and contract section 11 (file and dir names) |
| 20 | Test files sit where `design/layout.txt` says (`layout/test-location`). | L3 | contract section 11 (layout unit) |

## How to use

- A change that touches a surface an invariant covers must keep the invariant's check green. The
  gate (`scripts/gate`) runs L1 to L3; L4 and L5 run where the stack reference says they do.
- If an invariant has no tool for the detected stack, say so in the ADR. Do not restate it as prose.
- An escaped defect adds or tightens a row here only together with the check it points to
  (`scripts/postmortem.sh`).
