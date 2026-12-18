# ARBORA-PTE — Research

Governing plan: [plan.md](plan.md). No row of this spec is built yet. The rows name their planned modules, and this file grounds the code they reuse.

## Grounding

- Entry point: `arbora/api/invoke/pipeline.py:1157` (`invoke`) is the one pipeline `execution.run` enters.
- Registry: `arbora/api/ops/registry_factory.py:74` lists the op modules; the planned `composed_execution` module joins that tuple.
- Model operation: the `fleet.call` spec at `arbora/api/ops/fleet.py:638`, which `execution.run` mirrors.
- Gateway decision: `arbora/api/ops/_common.py:196` (`FleetCaller`) and its `decision` at `arbora/api/ops/_common.py:201`.
- Closed error enum: `arbora/api/errors.py:17` (`ArboraErrorCode`), owned by `ARBORA-OPS-R010`.
- Unknown tool refusal: `arbora/mcp_server/registration.py:134` raises `UNKNOWN_TOOL` today for the fleet surface.
- Trace and audit writers: `arbora/observability/trace_ontology.py:354` (`tool_call_properties`), `arbora/api/invoke/audit.py:15` (`run_audit_event`) and `arbora/security/audit_event.py:26` (`audit_event`).
- Capacity limiter: `arbora/api/domain/fleet/throttle_service.py` holds the capacity partitions, row `ARBORA-FLEET-R015`.
- Store: none; plan.md states the run is ephemeral, a fact of `ARBORA-PTE-R001`.
- Existing rows: `ARBORA-FLEET-R011` (authorized catalog projection), `ARBORA-FLEET-R015` and `ARBORA-FLEET-R015.6` (effect classification), `ARBORA-OPS-R010`.
- Cross-repo rows: none; spec.md names no cross-repository contract, and `ARBORA-PTE-R001` depends on no other repository.

## Assumptions

- A-1: The admitted set comes from the same projection `find` uses. Status: resolved-by-fact `arbora/api/ops/_common.py:201`. Decision: each call goes through `FleetCaller.decision`.
- A-2: Single-word codes cannot fill a Refuses clause. Status: decided D-1. Decision: `UNAVAILABLE` and `TIMEOUT` stay in the row prose and spec.md.
- A-3: Budget refusals need named codes. Status: decided D-2. Decision: a raised ceiling and the call cap use closed members that spec.md already lists.
- A-4: The first slice runs one runtime. Status: decided D-3. Decision: the worker runs Python, and the contract stays runtime-agnostic.

## Gap sweep

- crud: n/a: the operation creates no stored record, and each run is ephemeral
- consumers: ARBORA-PTE-R001
- config: ARBORA-PTE-R004
- docs: n/a: the served operation listing documents the operation and no row adds a document
- observability: ARBORA-PTE-R003
- security-privacy: ARBORA-PTE-R006
- performance: ARBORA-PTE-R004
- deploy: n/a: the worker runs inside the existing service and adds no deployment unit
- non-goals: n/a: durable receipts, a cancel operation and a second runtime are later slices in plan.md

## Contradictions

- same-repo: none found; `ARBORA-CATALOG-PROJECTION-R005` leaves composition to this family and duplicates no path
- cross-repo-index: none found; no other prefix serves a composed execution operation
- constitution: none found; the run adds no store, policy table or second decision path
- ecosystem-boundaries: none found; arbora owns served operations and the fleet gateway owns each call

## Decisions

- D-1: A Refuses clause names only codes with an underscore. `UNAVAILABLE` for a missing runtime and `TIMEOUT` for a wall-clock expiry stay in the prose.
- D-2: A budget above the tenant or policy ceiling refuses `POLICY_DENIED`. The call-count cap refuses `RATE_LIMITED`. A memory kill reports `INTERNAL` with its own reason, distinct from `TIMEOUT`.
- D-3: The first slice runs Python program text in a dedicated worker process, as spec.md assumes.

- D-4: spec.md lists every closed member a row names, so INVALID_ARGUMENT, CAPACITY_THROTTLED and UNAVAILABLE join the public contract.

## Alternatives

- Run program text inside the arbora process. Rejected: untrusted text must not share the host process.
- Let program text register its own tools. Rejected: the admitted set must be the only tool set.
- A JavaScript worker first. Rejected: plan.md defers a second runtime to a later slice.

## Review

- Author: spec-readiness author agent ARB-B
- Reviewer: spec-readiness reviewer agent ARB-B-REV
- R-1: R001 and R003 Refuses named INVALID_ARGUMENT and CAPACITY_THROTTLED, absent from the spec.md closed members. Both are real enum members (errors.py:24, :42). Closed by: ARBORA-PTE-R001 | decided D-4
- R-2: D-2 named INTERNAL for a memory kill but the R004 prose omitted it; INTERNAL has no underscore, so it stays in prose per D-1. Closed by: ARBORA-PTE-R004 | decided D-2
- R-3: Nothing is built, so every Outcome now says must. Grounding anchors checked real: pipeline.py:1157, _common.py:196/201, errors.py:17, audit.py:15, audit_event.py:26, trace_ontology.py:354, registration.py:134, fleet.py:638. Closed by: ARBORA-PTE-R003 | decided D-4
