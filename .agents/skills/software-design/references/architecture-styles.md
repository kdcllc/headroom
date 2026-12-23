# Architecture styles by hosting target

The table below is **practitioner consensus**, not a standard: widely repeated defaults from
engineering literature and experience, to be overridden with evidence. `detect.sh` supplies the
`hosting` value (see [contract.md](contract.md) section 1). Record the choice in an ADR using
[the ADR template](../assets/templates/adr/0001-architecture.md).

| Hosting | Default style | Shape |
| --- | --- | --- |
| `app-service` | Modular monolith | One deployable; modules with explicit public APIs and no cross-module internals |
| `container-apps` | Modular monolith | One image per deployable; split a service only with evidence below |
| `functions` | Serverless: thin trigger adapters | Triggers (HTTP, queue, timer) only parse input and call an SDK-free core; no business rules in the handler |
| `lambda` | Serverless: thin trigger adapters | Same as `functions`: handler maps the event, the core knows nothing of the cloud SDK |
| `aks` | Modular monolith, services by exception | Kubernetes is a runtime, not a reason to split; start with one service per bounded context at most |
| `ecs` | Modular monolith | As `container-apps` |
| `on-prem` | Modular monolith | Set by the user; same default |
| `unknown` | Modular monolith | Decide hosting first; keep the core hosting-agnostic |

## Rules of thumb

- **Modular monolith is the default.** It keeps refactoring cheap and deploys simple, while module
  boundaries preserve the option to extract later.
- **Microservices only with team and scaling evidence**: several teams that need independent
  release cadence, or components with measurably different scaling or availability needs. Without
  both kinds of evidence, the distribution cost (network failure, versioning, observability) is
  not paid back.
- **Serverless = thin trigger adapters around an SDK-free core.** The core is plain code with
  ports; adapters translate events. This keeps the core testable without the cloud.

## When to deviate

- Regulatory or security isolation forces a separate deployable.
- A component has a different runtime, language or scaling profile (batch vs. latency-sensitive).
- Independent teams already own separate release trains and the boundary is stable.
- Event-driven fan-out where a function per event is the simplest unit.

Write the deviation and its evidence in the ADR's Context and Decision sections.
