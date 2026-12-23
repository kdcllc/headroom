# ADR 0001: Architecture style

- Status: proposed | accepted | superseded by ADR NNNN
- Date: YYYY-MM-DD
- Hosting: <app-service | functions | container-apps | aks | lambda | ecs | on-prem>

## Context

What forces apply: hosting target, team size and ownership, scaling needs, constraints, and the
evidence for or against splitting into services.

## Decision

The chosen style (for example modular monolith) and why. Name rejected alternatives and the
evidence that would make us revisit.

## Bounded contexts

| Context | Responsibility | Public API (the only thing others may use) |
| --- | --- | --- |
| <name> | <one sentence> | <package / namespace / folder> |

## Allowed dependencies

List the permitted direction of imports, for example:

- `api` -> `application` -> `domain`
- `infrastructure` -> `application`, `domain`
- contexts depend on each other only through their public API

Everything not listed is forbidden.

## Fitness functions

Each rule above is enforced by a tool, not by review.

| Rule | Tool | Config path |
| --- | --- | --- |
| Layer and context import direction | import-linter / dependency-cruiser / NetArchTest | `<path to config>` |
| No cloud SDK in the core | <tool> | `<path to config>` |
| <rule> | <tool> | `<path to config>` |

## Consequences

What becomes easier, what becomes harder, and the follow-up work.
