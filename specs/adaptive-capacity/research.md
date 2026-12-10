# ARBORA-CAPACITY — Research

## Grounding

- Decision rule: `arbora/api/domain/fleet/error_budget.py:174` (`decide`) bounds the next limit by the floor and the engine headroom.
- Controller: `arbora/api/domain/fleet/throttle_service.py:336` (`ThrottleController`), with `process_window` at line 374 and `_raise` at line 417.
- Recorder and limiter: `arbora/api/domain/fleet/throttle_service.py:141` (`OutcomeRecorder`) and `arbora/api/domain/fleet/throttle_service.py:199` (`PartitionLimiter`).
- Fleet admission: `arbora/api/ops/fleet.py:554` (`_gateway_call`) wraps the forward in `CapacityGuard`.
- Binding: `arbora/fleet/capacity_binding.py:239` (`with_capacity`), called from `arbora/mcp_server/served_invocation.py:370`.
- Config: `arbora/mcp_server/served_invocation.py:411` reads `ARBORA_CAPACITY_AIMD`, and `arbora/api/domain/fleet/throttle_service.py:319` parses it.
- Proposals: `arbora/api/domain/fleet/capacity_proposals.py:112` (`build_proposal`), `:183` (`judge`), `:249` (`apply`) and `:277` (`read_back`).
- Operations: `arbora/api/ops/capacity.py:84` (`handle_capacity_status`) and `arbora/api/ops/capacity.py:108` (`handle_capacity_set_mode`).
- Questions: `arbora/api/ops/capacity_questions.py:136` (`handle_ingest_shortfall_get`) and `arbora/api/ops/capacity_questions.py:167` (`handle_run_adjustment_get`).
- Throttled code: `arbora/api/errors.py:257` maps `CAPACITY_THROTTLED` to HTTP 429.
- Scaling: `arbora/api/ops/fleet_scaling.py:127` calls `validate_scale_intent`, and `arbora/mcp_server/served_invocation.py:574` binds `ScaleIntentReconciler`.
- Index grant: `arbora/api/domain/ingest/service.py:333` (`resource_grant_bytes`) and `arbora/api/ops/resource_grants.py:74` (`LOAD_CAP_EXCEEDED`).
- Leases: `arbora/api/ops/capacity_lease.py:183` and `arbora/fleet/capacity_leases.py:81`, and the runner `arbora/fleet/lease_runner.py:117`.
- Load driver: `scripts/agent_load.py:89` (`level_report`) and `scripts/agent_load.py:113` (`qualify`).
- Cross-repo rows: `MEDULLA-PLACEMENT-R001.15`, `MEDULLA-DECISION-ENGINE-R824`, `MEDULLA-DECISION-ENGINE-R825`, `MEDULLA-PLACEMENT-R786` and `MEDULLA-REPO-INGEST-R006.4`.

## Assumptions

- A-1: The AIMD config comes from the environment, not a config file. Status: resolved-by-fact `arbora/mcp_server/served_invocation.py:411`. Decision: `ARBORA-CAPACITY-R001.4` names `ARBORA_CAPACITY_AIMD`.
- A-2: Controller codes such as `VERDICT_UNAVAILABLE` are recorded reasons, not caller refusals. Status: resolved-by-fact `arbora/api/domain/fleet/throttle_service.py:460`. Decision: those rows write `Refuses: none`.
- A-3: Scaling contracts raise typed Python errors without codes. Status: resolved-by-fact `arbora/fleet/scaling/scaling_intent_reconciler.py:205`. Decision: those rows write `Refuses: none` and name the error in the matrix.

## Gap sweep

- crud: ARBORA-CAPACITY-R754.1
- consumers: ARBORA-CAPACITY-R754.3
- config: ARBORA-CAPACITY-R001.4
- docs: n/a: the quickstart describes the lease command, and no new guide is added
- observability: ARBORA-CAPACITY-R001.3.4
- security-privacy: ARBORA-CAPACITY-R754.6
- performance: ARBORA-CAPACITY-R004
- deploy: ARBORA-CAPACITY-R002
- non-goals: ARBORA-CAPACITY-R754

## Contradictions

- same-repo: C-1 to C-6
- cross-repo-index: none found; every cited medulla row resolves in the index
- constitution: none found; Arbora holds no capacity policy table, and the engine decides each raise
- ecosystem-boundaries: none found; the engine owns ceilings and leases, and Arbora serves and applies them
- C-1: rows placed the throttle, budget, proposal and scaling modules under `arbora/fleet/`. Resolution: resolved ARBORA-CAPACITY-R001.4; rows name `arbora/api/domain/fleet/`.
- C-2: rows said the recorder, controller, limiter and binding do not exist yet. Resolution: resolved ARBORA-CAPACITY-R001.5; rows name the existing chain.
- C-3: `ARBORA-CAPACITY-R001.5` placed the limiter in the multiplexer, but `CapacityGuard` runs it in `_gateway_call`. Resolution: resolved ARBORA-CAPACITY-R001.5.
- C-4: `ARBORA-CAPACITY-R001.4` named a config file section, but the code reads `ARBORA_CAPACITY_AIMD`. Resolution: resolved ARBORA-CAPACITY-R001.4.
- C-5: `ARBORA-CAPACITY-R004` said no load driver exists, but `scripts/agent_load.py` and its tests exist. Resolution: resolved ARBORA-CAPACITY-R004; the row describes the driver.
- C-6: `ARBORA-CAPACITY-R754.1` said `CAPACITY_UNAVAILABLE` is never emitted, but a decision other than accepted or replayed emits it. Resolution: resolved ARBORA-CAPACITY-R754.1.

## Decisions

- D-1: `ARBORA-CAPACITY-R004` drops its audit-packet references and evidence paths. The row now states the shipped driver only.
- D-2: A refusal code without an underscore stays in the row text only. The readiness grammar reads upper-snake codes with an underscore.
- D-3: `ARBORA-CAPACITY-R752` keeps its open caller. The gate is bound, and no gateway path reads it yet.

## Alternatives

- Arbora-held AIMD constants for models. Rejected: the engine `model_capacity` decision owns model limits.
- A lease pool in Arbora. Rejected: the engine records every lease transition.
- Limiting inside the multiplexer. Rejected: the served `fleet.call` boundary already knows the partition.

## Review

- Author: spec-readiness author agent ARB-A
- Reviewer: spec-readiness reviewer agent ARB-B
- R-1: Open item D-1. `ARBORA-CAPACITY-R004` matches `scripts/agent_load.py`: levels 1, 8 and 32, 1,000 requests, p95 2,000 ms, 1 percent, 30 s timeout, exit 0, 1 and 2, `QUALIFICATION_REFUSED` and anchors 219, 179, 89 and 113. Closed by: decided D-1
- R-2: `ARBORA-CAPACITY-R001.3.3` called `CAPACITY_EPOCH_CONFLICT` a refusal and omitted the digest-match hold. In code `apply` returns a held result. Closed by: ARBORA-CAPACITY-R001.3.3
- R-3: Checked the open-caller claims of `ARBORA-CAPACITY-R752`, `ARBORA-CAPACITY-R750.751`, `ARBORA-CAPACITY-R750.753` and `ARBORA-CAPACITY-R750.754`. The gate is bound only, and no production code calls the three evaluators. Closed by: decided D-3
- R-4: Every cited scaling, throttle and lease file exists, and every Refuses code resolves in code. `CAPACITY_THROTTLED` maps to 429 and -32029. Closed by: ARBORA-CAPACITY-R001.5
- R-5: Sampled 11 of 30 rows (R001.3.1, R001.3.3, R001.5, R004, R750.751, R750.753, R750.754, R752, R753, R754.1, R002 by code grep) against file and line. Closed by: ARBORA-CAPACITY-R754.1
