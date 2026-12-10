# ARBORA-RELEASE — Research

## Grounding

- Release plan: `arbora/deployment/cli.py:35` (`_run_release_plan`) calls `arbora/deployment/release_candidate.py:294` (`plan_candidate`).
- Exit audit: `arbora/deployment/exit_criteria.py:46` (`audit_exit_criteria`) and `arbora/deployment/exit_criteria.py:68` (`passed_node_ids_from_junit`).
- Matrix model: `arbora/deployment/release_candidate.py:103` (`read_exit_criteria_matrix`) and `arbora/deployment/release_candidate.py:268` (`ExitCriteriaUnmet`).
- Local gates: `arbora/deployment/release_candidate.py:358` (`gate_release`) and `arbora/deployment/local_gates.py:47` (`require_green_local_gates`).
- Plan run: `arbora/api/ops/plans.py:827` (`handle_plan_run`) and `arbora/api/ops/plans.py:214` (`decide_task_plan`).
- Plan execution: `arbora/api/ops/plan_execution.py:68` (`run_plan_for`) and `arbora/api/ops/plan_execution.py:276` (`execute_task_plan`).
- Step tools: `arbora/api/ops/plan_fleet_steps.py:87` (`FleetStepTools`) and `arbora/api/ops/plan_fleet_steps.py:73` (`NATIVE_IDEMPOTENCY`).
- Step refusals: `arbora/api/ops/plan_fleet_steps.py:150` refuses an unnamed tool with `SCOPE_DENIED`.
- Foreach: `arbora/api/ops/plan_fleet_steps.py:238` and `arbora/api/ops/plan_fleet_steps.py:259` hold the foreach step failures.
- Replay owner: `arbora/api/domain/mcp_server/effect_journal.py:101` (`EgEffectJournal`).
- Child interaction: `arbora/a2a/authority.py:695` (`admit_child_message`) and `arbora/a2a/authority.py:757` (`admit_continuation`).
- Fleet acceptance: `arbora/api/ops/fleet.py:249` (`handle_fleet_acceptance`) and `arbora/api/domain/fleet/acceptance.py:150` (`check_fleet`).
- Audit reference: `arbora/api/invoke/pipeline.py:312` (`_record`) and `arbora/api/invoke/pipeline.py:357` (`_with_audit_ref`).
- Cross-repo rows: `MEDULLA-CQ-ORCH-R001`, `MEDULLA-DURABLE-KERNEL-R865`, `MEDULLA-DECISION-ENGINE-R134.111.21` and `MERISTEM-RUN-R001.6.1`.

## Assumptions

- A-1: A step failure code is data in the reply, not an operation refusal. Status: resolved-by-fact `arbora/api/ops/plan_fleet_steps.py:208`. Decision: foreach codes stay in the Outcome and leave `Refuses:`.
- A-2: `ACCEPTANCE_BLOCKED` is set on the receipt, not raised. Status: resolved-by-fact `arbora/api/ops/fleet.py:271`. Decision: the row still names it under `Refuses:`.
- A-3: Single-word codes are outside the readiness grammar. Status: decided D-1. Decision: `UNAVAILABLE` and `UNAUTHENTICATED` stay in the row text only.

## Gap sweep

- crud: n/a: the release flow keeps no stored entity, and the matrix is versioned text
- consumers: ARBORA-RELEASE-R003.9
- config: ARBORA-RELEASE-R003.9
- docs: n/a: the quickstart describes the release plan, and no new guide is added
- observability: ARBORA-RELEASE-R003.4.18
- security-privacy: ARBORA-RELEASE-R003.4.8
- performance: ARBORA-RELEASE-R003.4.1
- deploy: ARBORA-RELEASE-R001.1
- non-goals: ARBORA-RELEASE-R003.4.1

## Contradictions

- same-repo: C-1 to C-5
- cross-repo-index: C-6
- constitution: none found; the release plan never applies and holds no policy table
- ecosystem-boundaries: none found; the engine decides the plan, and the harness runs it
- C-1: plan-run rows placed `run_plan_for`, `execute_task_plan`, `FleetStepTools` and the step keys in `plans.py`. Resolution: resolved ARBORA-RELEASE-R003.4.1; rows name `plan_execution.py` and `plan_fleet_steps.py`.
- C-2: rows called built code new or planned, including the matrix file, the child operations and the fleet acceptance check. Resolution: resolved ARBORA-RELEASE-R003.9; rows name the existing code.
- C-3: `ARBORA-RELEASE-R003.1` said the audit still took `ExitCriterion`, but it takes `ExitCriterionRow`. Resolution: resolved ARBORA-RELEASE-R003.1.
- C-4: `ARBORA-RELEASE-R003.4.3` named older harness and engine pins than the manifest holds. Resolution: resolved ARBORA-RELEASE-R003.4.3; the row names the manifest pins.
- C-5: `ARBORA-RELEASE-R003.4.6` named a new `_map_plan_to_run_plan`, but `run_plan_for` maps each task. Resolution: resolved ARBORA-RELEASE-R003.4.6.
- C-6: seven `MERISTEM-BOUNDARY` ids resolve only through meristem's alias table, and the index does not hold them. Resolution: resolved ARBORA-RELEASE-R003.4.1; every row now cites the `MERISTEM-RUN` target.

## Decisions

- D-1: A refusal code without an underscore stays in the row text only. The readiness grammar reads upper-snake codes with an underscore.
- D-2: `gate_release` is still called only by tests. `ARBORA-RELEASE-R002` keeps that wiring as open work.

## Alternatives

- An Arbora planner for task plans. Rejected: the engine `TaskPlan` decision owns plan validation.
- A replay store in Arbora. Rejected: the engine effect journal already returns recorded outcomes.
- A second exit-criteria model. Rejected: one matrix model keeps the audit and the file aligned.

## Review

- Author: spec-readiness author agent ARB-A
- Reviewer: spec-readiness reviewer agent ARB-B
- R-1: `ARBORA-RELEASE-R003.4.13` cited `test_model_receives_only_permitted_history_with_fresh_limits`, which does not exist. Closed by: ARBORA-RELEASE-R003.4.13 (real tests listed, harness-input and unsupported-history tests marked planned)
- R-2: The third continuation test is named for unsupported histories but never asserts `CONTINUATION_HISTORY_UNSUPPORTED`. Closed by: ARBORA-RELEASE-R003.4.13
- R-3: Seven `MERISTEM-BOUNDARY` ids do not resolve in the index. The standard says a moved row takes its new ID everywhere. Closed by: ARBORA-RELEASE-R003.4.1
- R-4: `ARBORA-RELEASE-R003.4.14` gave the item key as `<run_id>:<task_id>:<index>`, but code uses `plan-step:<record>:<task>:<index>`. It also omitted `FOREACH_ITEM_UNRESOLVED`. Closed by: ARBORA-RELEASE-R003.4.14
- R-5: `ARBORA-RELEASE-R003.4.14` and `ARBORA-RELEASE-R003.4.15` said Refuses none while naming refusal codes. Closed by: ARBORA-RELEASE-R003.4.14 and ARBORA-RELEASE-R003.4.15
- R-6: Stale planned and new labels on tests and files that exist (`tests/release/*`, shipped-matrix test, foreach tests), and a stale line 934 for `handle_plan_run`. Closed by: ARBORA-RELEASE-R003.2
- R-7: Sampled 15 of 35 rows (R001.1, R002, R003.1, R003.2, R003.4.1, R003.4.3, R003.4.5, R003.4.9, R003.4.12, R003.4.13, R003.4.14, R003.4.15, R003.9, R003.10, R003.4.18) plus a grep of every refusal code. Every code exists, and R002's claim that only tests call `gate_release` holds. Closed by: ARBORA-RELEASE-R002
