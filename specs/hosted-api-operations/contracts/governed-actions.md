# Governed actions served by the door

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `orchestration-vocabulary/contracts/governed-actions.md and decision-engine/contracts/arbora-governed-actions.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-ORCH-VOCAB-R821
Provider: medulla MEDULLA-ORCH-VOCAB-R821.14
Provider: medulla MEDULLA-ORCH-VOCAB-R821.11
Provider: medulla MEDULLA-ORCH-VOCAB-R821.4
Provider: medulla MEDULLA-ORCH-VOCAB-R821.2
Provider: medulla MEDULLA-DECISION-ENGINE-R704.12
Provider: medulla MEDULLA-DECISION-ENGINE-R911.3
Provider: medulla MEDULLA-DECISION-ENGINE-R704.16
Provider: medulla MEDULLA-UNIFIED-DATA-PLANE-R766.3
Provider: medulla MEDULLA-ORCH-VOCAB-R821.10
Provider: medulla MEDULLA-UNIFIED-DATA-PLANE-R766.2
Consumer: arbora ARBORA-OPS-R992
Consumer: arbora ARBORA-OPS-R993
Consumer: arbora ARBORA-OPS-R993.1
Consumer: arbora ARBORA-OPS-R993.2
Consumer: arbora ARBORA-OPS-R997
Consumer: arbora ARBORA-OPS-R997.1
Consumer: arbora ARBORA-OPS-R997.2
Consumer: arbora ARBORA-OPS-R997.3
Consumer: arbora ARBORA-OPS-R997.5
Consumer: arbora ARBORA-OPS-R997.6

## Wire shape

- `ARBORA-OPS-R992`: the plan_ref stays opaque; the stored object is the engine governed action. Wire change: yes (three refusal codes are replaced, no alias kept).
- `ARBORA-OPS-R993.1`: the inbox operations keep their names and result fields; refusal codes change as listed. Wire change: yes (codes replaced, no alias).
- `ARBORA-OPS-R993.2`: operations keep their names; refusal codes become the governed ones. Wire change: yes (codes replaced).
- `ARBORA-OPS-R997.1`: three operations: `propose` (verb write, scope `governed:propose`), `transition` (verb act, scope `governed:decide` for approve, deny, revoke and withdraw, scope `governed:execute` for begin, finish_ok, finish_err), `read` (verb ask, scope `kg:read`); all idempotency key required. Wire change: yes (three operations).
- `ARBORA-OPS-R997.2`: uses the three governed methods; kind params as above; refusal codes pass through. Wire change: no.
- `ARBORA-OPS-R997.3`: operations `alert.case.apply` (verb act, effect WRITE, scope `incident:write`, idempotency key) and `alert.case.get` (verb ask, scope `kg:read`). Wire change: yes (two operations).
- `ARBORA-OPS-R997.5`: uses the governed methods; params as above. Wire change: no.
- `ARBORA-OPS-R997.6`: uses the governed methods. Wire change: no.

## Refusal codes

- `GOVERNED_ALREADY_SPENT`: `begin` was already applied to the action.
- `GOVERNED_EXPIRED`: the approval or the execute deadline lapsed.
- `GOVERNED_DIGEST_MISMATCH`: the digest the caller bound differs from the stored bound digest.
- `TRANSITION_REFUSED`: the engine refused an edge that is not legal in the action state.
- `GOVERNED_SELF_APPROVAL`: the approver is the proposer, its delegate or the executor.
- `GOVERNED_APPROVER_NOT_AUTHORIZED`: the caller holds no scope of the kind approver scopes.
- `GOVERNED_DUPLICATE_APPROVER`: the same principal or its delegate approves twice.
- `GOVERNED_KIND_UNKNOWN`: the kind is not declared for the tenant.
- `GOVERNED_KIND_INVALID`: the engine refusal of `MEDULLA-ORCH-VOCAB-R821` passes through unchanged.
- `GOVERNED_PARAMS_INVALID`: the engine refusal of `MEDULLA-ORCH-VOCAB-R821` passes through unchanged.
- `GOVERNED_ACTION_NOT_FOUND`: the engine refusal of `MEDULLA-ORCH-VOCAB-R821` passes through unchanged.
- `GOVERNED_EXECUTOR_NOT_PROCESS`: the engine refusal of `MEDULLA-ORCH-VOCAB-R821` passes through unchanged.
- `GOVERNED_REFERENCE_INVALID`: the engine refusal of `MEDULLA-ORCH-VOCAB-R821` passes through unchanged.
- `GOVERNED_AUDIT_UNAVAILABLE`: the engine refusal of `MEDULLA-ORCH-VOCAB-R821` passes through unchanged.
- `TENANT_SCOPE_REQUIRED`: the engine refusal of `MEDULLA-ORCH-VOCAB-R821` passes through unchanged.
- `PLAYBOOK_EVALUATE_ONLY`: the engine refused an execute for a playbook that is untested or has no approved action.
- `CASE_APPROVAL_REQUIRED`: the engine case needs an approval that is missing.
- `SELF_APPROVAL`: the approver is the proposer or its delegate.
- `CASE_TRANSITION_REFUSED`: the engine refused the alert case edge.
- `CASE_NOT_AUTO_APPROVABLE`: the case does not meet the declared low-risk guard.
- `WORK_ITEM_KIND_UNKNOWN`: a submit names a kind the tenant has not registered.

## Authoritative types

- `ARBORA-OPS-R992`: `PlanState` stays the six names; `plan_state_of(action_state: str) -> PlanState`; `ERROR_MAP: dict[str, str]` from the three old codes to the three governed codes.
- `ARBORA-OPS-R993.1`: `ItemParams` (`operation: str`, `params_digest: str`, `gate_class: Literal["legal_filing","money_movement","publishing","production_qa"]`); `item_view(action) -> ApprovalItem`.
- `ARBORA-OPS-R993.2`: `ElevationParams` (`principal: str`, `role: str`, `window_s: int`, `reason: str`).
- `ARBORA-OPS-R997.1`: `GovernedActionClient.propose(context, kind, params, idempotency_key) -> Action`, `.transition(context, action_id, event, evidence=None) -> Action`, `.read(context, read) -> dict`; `Action` (frozen: `action_id`, `kind`, `state`, `bound_digest`, `approvals: tuple[dict, ...]`, `expires_at: int`, `revision: int`, `audit: tuple[dict, ...]`).
- `ARBORA-OPS-R997.2`: `HealProposal` (`playbook_id: str`, `revision: int`, `step_id: str`, `target_id: str`, `preview_digest: str`); `propose_heal(context, proposal) -> Action`; `run_heal(context, action_id) -> HealResult` (`state`, `receipt_digest`).
- `ARBORA-OPS-R997.3`: `CaseApplyParams` (`case_id: str`, `event: str`, `evidence: dict[str, str] | None`); the answer is the engine case body.
- `ARBORA-OPS-R997.5`: `register_manifest_kinds(context, parent_action_id: str, manifest: list[KindDecl]) -> list[str]` (action ids); `KindDecl` (`kind: str`, `schema_version: int`, `owner: str`, `description: str`).
- `ARBORA-OPS-R997.6`: `ARBORA_WORK_KINDS: tuple[str, ...]` (12 entries); `register_arbora_kinds(context, provision_action_id: str) -> list[str]`.

## Test vectors

- `tests/api/test_plan_lease_machine.py::test_the_six_edges_run_over_the_governed_action_and_old_codes_are_gone`.
- `tests/api/test_approvals_ops.py::test_decide_runs_over_the_governed_action_and_the_old_codes_are_replaced`.
- `tests/api/test_access_elevation_governed.py::test_two_distinct_approvers_apply_an_elevation_and_one_principal_counts_once`.
- `tests/api/test_governed_actions_served.py::test_propose_transition_and_read_forward_the_engine_record_and_the_mirror_equals_the_machine_table`.
- `tests/api/test_heal_governed_served.py::test_a_heal_runs_only_after_approval_of_the_same_digest_and_only_once`.
- `tests/api/test_alert_case_ops.py::test_apply_forwards_the_event_and_every_engine_refusal_passes_through_with_no_local_state`.
- `tests/fleet/test_kind_registration.py::test_manifest_kinds_register_by_reference_and_an_extra_kind_needs_its_own_approval`.
- `tests/fleet/test_kind_registration.py::test_a_new_tenant_registers_all_twelve_kinds_under_one_provisioning_approval`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
