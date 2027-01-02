# Delivery tasks and evidence

- [ ] T001 ARBORA-CAPACITY-R001 Identify the current fleet admission point and published engine CapacityCell/lease methods; record exact package versions and contract digest.
- [ ] T002 ARBORA-CAPACITY-R001 Add a pure, partitioned AIMD controller and deterministic budget-window fixtures.
- [x] T003 ARBORA-CAPACITY-R001.1 (child, producer): `arbora/fleet/error_budget.py` + `tests/fleet/test_error_budget.py`.
- [ ] T004 ARBORA-CAPACITY-R001 Connect one limiter to the existing fleet dispatch path; prove observe mode does not enforce.
- [x] T005 ARBORA-CAPACITY-R002 Add `capacity.throttle.status` and `capacity.throttle.set_mode` to the shared hosted operation registry with exact scopes, audit reservation and parity tests.
- [ ] T006 ARBORA-CAPACITY-R001 Prove fail-closed stale premise, unavailable policy/audit, tenant isolation and restart behavior.
- [ ] T007 ARBORA-CAPACITY-R001 Run all portable source, scanner and package gates on an exact commit; attach CI and artifact identity.
- [ ] T008 ARBORA-CAPACITY-R001 Run disposable served fault injection for observe and enforce modes; attach redacted decision and refusal receipts.

**Evidence:** None recorded for this complete Arbora contract. Existing fleet/control-plane source is wiring inventory, not acceptance proof.

## Additional owner requirements

- [ ] T009 ARBORA-CAPACITY-R001.2 - Deliver every requirement in requirements.md.
- [ ] T010 ARBORA-CAPACITY-R003 - Deliver every requirement in requirements.md.
- [ ] T011 ARBORA-CAPACITY-R004 - Bind the AU driver and implement the served load profile, complete report, and threshold refusals in plan.md.
- [ ] T012 ARBORA-CAPACITY-R001.3 - Deliver every requirement in requirements.md.
- [ ] T013 ARBORA-CAPACITY-R001.4 - Add the outcome recorder and the controller loop that calls `decide` and stores the decision, as requirements.md defines.

## Row coverage

- [ ] T014 ARBORA-CAPACITY-R001.3.1 Add the capacity proposal builder in `arbora/fleet/capacity_proposals.py`.
- [ ] T015 ARBORA-CAPACITY-R001.3.2 Add the engine verdict call `judge` in `arbora/fleet/capacity_proposals.py`.
- [ ] T016 ARBORA-CAPACITY-R001.3.3 Add `apply` for allowed proposals, covering narrowing, a ceiling raise and a scaling intent.
- [ ] T017 ARBORA-CAPACITY-R001.3.4 Add applied-state `read_back` and the `capacity.throttle.receipt.get` operation.
- [ ] T018 ARBORA-CAPACITY-R001.5 Add `PartitionLimiter` at the fleet forward path, with `CAPACITY_THROTTLED` refusals.
- [ ] T019 ARBORA-CAPACITY-R750.750 Wire `validate_scale_intent` of `scaling_authority.py` into the controller apply step.
- [ ] T020 ARBORA-CAPACITY-R750.751 Wire `AuthenticatedSignalProvider` of `scaling_signal_authority.py` into the controller signal read.
- [ ] T021 ARBORA-CAPACITY-R750.752 Wire `ScaleIntentReconciler` into the controller apply step for replica changes.
- [ ] T022 ARBORA-CAPACITY-R750.753 Wire `evaluate_scale` of `service_scale_units.py` into the controller loop.
- [ ] T023 ARBORA-CAPACITY-R750.754 Wire `place` of `resource_pool_authority.py` into the controller placement step.
- [ ] T024 ARBORA-CAPACITY-R750.755 Wire the reservation and development-lane transports into the controller.
- [ ] T025 ARBORA-CAPACITY-R751 Gate every limit raise on an engine `allow` verdict and record the receipt.
- [ ] T026 ARBORA-CAPACITY-R752 Add `ModelCapacityGate` that applies the engine per-model decision with a fallback of 1.
- [x] T9542 ARBORA-CAPACITY-R752.1 The places of a model go to the waiting runs in a fair order. Bound to tests/fleet/test_model_places.py::test_a_run_with_many_requests_does_not_keep_out_another_run.
- [x] T9543 ARBORA-CAPACITY-R752.2 Every model request of arbora goes through one door. Bound to tests/architecture/test_one_model_door.py::test_nothing_in_arbora_reaches_a_model_past_the_door.
- [x] T9544 ARBORA-CAPACITY-R752.3 Several arbora processes share the places of a model. Bound to tests/fleet/test_model_places.py::test_the_health_report_names_another_number_of_live_processes.
- [x] T9545 ARBORA-CAPACITY-R752.4 Waiting is visible and has an end. Bound to tests/fleet/test_model_places.py::test_nobody_waits_for_ever_and_the_answer_has_a_name.
- [x] T9546 ARBORA-CAPACITY-R752.5 A dependency plan runs no more steps at once than its model has places. Bound to tests/mcp_server/test_task_plan_settings.py::test_a_plan_runs_no_more_steps_at_once_than_its_model_has_places.
- [ ] T9547 ARBORA-CAPACITY-R752.6 Arbora processes wait in one line for a model. Bound to tests/fleet/test_model_places.py::test_two_processes_wait_in_one_line.
- [x] T9548 ARBORA-CAPACITY-R752.7 The bounds of a run come from the operator, and a run that meets one says which. Bound to tests/core/test_run_bounds.py::test_a_plan_has_no_fixed_number_of_steps.
- [ ] T9589 ARBORA-CAPACITY-R752.8 A large plan reaches the engine in parts. Bound to tests/api/test_task_plans.py::test_a_large_plan_runs_in_parts.
- [x] T9660 ARBORA-CAPACITY-R752.9 An answer that takes long takes no place away. Bound to tests/test_real_boot_many_runs.py::test_the_runs_do_not_wait_for_each_other.
- [ ] T9808 ARBORA-CAPACITY-R752.10 One tenant does not take every place of a model. Bound to tests/fleet/test_tenant_places.py::test_a_tenant_at_its_cap_waits_while_another_one_gets_the_free_place. Size: M, 1 PR.
- [ ] T027 ARBORA-CAPACITY-R753 Pass `max_working_bytes` from the host grant on each `IndexRepository` job.
- [ ] T028 ARBORA-CAPACITY-R754 Build-slot leases are served through the one door, and one command runs a child under a lease (rollup).
- [ ] T029 ARBORA-CAPACITY-R754.1 Six served operations request, start, renew, release, revoke and inspect a lease.
- [ ] T030 ARBORA-CAPACITY-R754.2 Admission: the holder is the verified caller, never a parameter.
- [ ] T031 ARBORA-CAPACITY-R754.3 The command `arbora lease run` and its run state machine.
- [ ] T032 ARBORA-CAPACITY-R754.4 Heartbeat while the child runs, and kill the child if the lease is lost.
- [ ] T033 ARBORA-CAPACITY-R754.5 Release on exit and on signal.
- [ ] T034 ARBORA-CAPACITY-R754.6 The child never inherits the lease handle; hot-path proof.
- [ ] T035 [US1] ARBORA-CAPACITY-R750.756 Deliver the admission wiring: the fleet admission asks the engine through the R750.755 transport; apply admit/queue/refuse per endpoint and class with the reserved chat share intact.
- [ ] T036 [US1] ARBORA-CAPACITY-R755 Deliver the served running-agents read: one operation returning every running or queued agent with run, class, endpoint, state and stage.
- [x] T037 [US1] ARBORA-CAPACITY-R756 Deliver the pause and resume operations beside the existing cancel; the R755 read lists the controls per agent. Bound to tests/api/test_agent_run_controls.py::test_pause_and_resume_change_the_next_read_and_refuse_wrong_transitions.
- [x] T9695 [US1] ARBORA-CAPACITY-R756.1 A pause of a run holds everything below it. Bound to tests/fleet/test_tree_pause.py::test_a_paused_tree_begins_nothing_new_and_goes_on_after_the_resume. Size: M, 2 PRs, 12 hours.
- [x] T9696 [US1] ARBORA-CAPACITY-R756.2 A paused tree is still paused after a restart, and a resume repeats nothing. Bound to tests/fleet/test_tree_pause.py::test_a_restart_keeps_the_pause_and_each_agent_runs_once. Size: M, 1 PR, 8 hours.
- [ ] T9697 [US1] ARBORA-CAPACITY-R756.3 Everybody sees which part of a tree is paused. Bound to tests/fleet/test_tree_pause.py::test_the_pause_is_shown_per_step_and_for_the_tree. Size: S, 1 PR, 4 hours.
- [ ] T9698 [US1] ARBORA-CAPACITY-R756.4 A person moves an agent to another priority. Bound to tests/api/test_agent_run_controls.py::test_a_background_agent_cannot_outrank_the_chat_reserve. Size: S, 1 PR, 4 hours.
- [x] T9714 [US1] ARBORA-CAPACITY-R756.5 A stop reaches a run in another process before its next step. Bound to tests/fleet/test_agent_stop.py::test_a_stop_from_another_process_is_seen_before_the_next_step. Size: S, 1 PR, 4 hours.
- [x] T9719 [US1] ARBORA-CAPACITY-R756.6 An administrator stops, pauses and resumes the run of another person. Bound to tests/scenarios/test_agent_graph_real_boot.py::test_people_control_runs_of_another_process_and_only_their_own. Size: S, 1 PR, 4 hours.
- [ ] T9727 [US1] ARBORA-CAPACITY-R756.7 An administrator sees the running agents of everybody. Bound to tests/fleet/test_running_agents_read.py::test_an_administrator_lists_the_agents_of_everybody. Size: S, 1 PR, 4 hours.
- [x] T038 [US1] ARBORA-CAPACITY-R750.757 Make each admission one machine with a guard on the endpoint limit and an exact release. Size: M, 1 PR, 4 hours.
- [ ] T9006 [US1] ARBORA-CAPACITY-R757 The model registry holds remote tensor endpoints with their capacity bounds.
  - Files: `arbora/api/ops/models.py`, new: `arbora/models/tensor_endpoints.py`, `arbora/api/errors.py`, new: `tests/api/test_model_endpoint_registry.py`.
  - Types: `TensorEndpoint` (frozen model: `name: str`, `url: AnyHttpUrl`, `artifact_digest: str`, `max_concurrency: int`, `max_payload_bytes: int`, `latency_classes: list[Literal["control","interactive","bulk"]]`, `credential_ref: str`); `AdmitRequest` (`name`, `artifact_digest`, `payload_bytes`, `latency_class`, `deadline_ms: int`, `idempotency_key`); `AdmitReceipt` (`token: str`, `endpoint: str`, `expires_at_ms: int`).
  - Wire: operations `models.endpoint.register` (verb manage, scope `model:manage`), `models.endpoint.get` (verb ask, scope `kg:read`), `models.endpoint.admit` (verb act, scope `model:infer`); request and answer bodies are the types above; the refusal codes are the engine-visible strings of the seam. Wire change: yes (three new operations).
  - Refusal triggers: MODEL_ENDPOINT_UNREGISTERED: the endpoint name is not in the registry of the caller tenant (declared in `arbora/api/errors.py`); MODEL_ENDPOINT_CAPACITY_EXCEEDED: the in-flight calls of the endpoint already equal `max_concurrency`, or the request payload exceeds `max_payload_bytes`, or a new name would be endpoint 101 of the tenant; the details carry `limit` and `scope`, which is `calls`, `payload` or `endpoints` (declared in `arbora/api/errors.py`); INVALID_ARGUMENT: the endpoint does not list the `latency_class`, `deadline_ms` is missing or outside 1 to 600000, or the url is not allowed; the details name the field (declared in `arbora/api/errors.py`)
  - Machine: n/a: the row holds no lifecycle and stores no state of its own
  - Storage: one engine KV record per endpoint, namespace `tensor_endpoints`, key the endpoint name, value the JSON of `TensorEndpoint`; the in-flight counter is memory only and resets at restart. Migration: none, the namespace is new.
  - Flags: no feature flag and no setting; the code ships in every arbora build profile.
  - Semantics: concurrency: the counter check and increment run under one lock per endpoint; idempotency: `admit` with the same `idempotency_key` returns the same token and holds one slot; durability: the entry is durable in the engine KV, a token lapses after `expires_at_ms` (the clock of arbora at admission plus `deadline_ms` plus 5000 ms) and the slot is released then.
  - Limits: name 1 to 64 characters of `[a-z0-9._-]`; `max_concurrency` 1 to 64; `max_payload_bytes` 1 to 268435456 (256 MiB); `deadline_ms` 1 to 600000 ms, required, counted from the arrival of the request; at most 100 endpoints per tenant, an update of an existing name not counted; the url is at most 2048 characters.
  - Observability: gauge `arbora_tensor_endpoint_inflight{endpoint}`, counter `arbora_tensor_endpoint_refusals_total{code}` and trace event `tensor_endpoint_admitted`.
  - Security: registration needs `model:manage`, admission needs `model:infer`; the url must be https and may not resolve to a loopback, private or link-local address (refused `INVALID_ARGUMENT`); `credential_ref` is a secret reference and the value never enters a record, a log or an answer; entries are tenant-scoped.
  - Out of scope: the tensor transport and its TLS and payload codes (SCION-CENTRALIZED-CAPABILITIES-R062), the engine checks of signature and digest after the call (MEDULLA-MODEL-SERVING-R007) and model hosting.
  - Accept: `uv run pytest tests/api/test_model_endpoint_registry.py -k test_register_admit_and_release_hold_the_bounds_and_refuse_by_name`.
  - Docs: n/a: the operation and its refusals are documented by the generated registry and these rows
- [ ] T039 [US1] ARBORA-CAPACITY-R758 Add the tensor endpoint kind to the model registry with its pin, class and limits. Size: S, 1 PR, 3 hours.
