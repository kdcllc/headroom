# Layer 7 review checklist

Apply this only to a critical surface (as named in the ADR under `design/adr/`) or a new bounded context. Run
it once, independent of the author, after the L1 to L5 checks pass. Skip it for everything else.

1. Problem framing: does the change solve the stated user problem, and is the user-facing behaviour coherent?
2. Architectural fit: does it belong in this bounded context, and does it need a new ADR?
3. Consumers with no static type edge (config keys, strings, queues, HTTP payloads): can the change silently alter their meaning?
4. Failure paths: partial failure, retry and idempotency, fail-closed state, rollback scope.
5. Boundary and versioning: api-versions, schema evolution, backward compatibility.
6. Tenant, auth and approval scope at every new entry point.
7. Time and concurrency: wake, sleep and keep-alive paths, timeouts, clock assumptions.
8. Every finding names its mechanism (how it fails) and the Layer 1 to 5 check that would have caught it; a finding without both is dropped, and an escaped one goes to `scripts/postmortem.sh`.
