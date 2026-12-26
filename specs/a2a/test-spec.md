# ARBORA-A2A — test contract

## A2A task and approval projection

| Test | Requirement | Setup and expected result |
|---|---|---|
| A2A-T01 | A2A-01 | With fixture human and tenant, fetch filtered Agent Card, send a task with idempotency key, replay key and get same task, list it by cursor, cancel pending task. Missing key and foreign-tenant task refuse. |
| A2A-T02 | A2A-01, A2A-02 | Start local ephemeral engine/agent services. Stream ordered durable events; disconnect and resubscribe with cursor after restart. Each event arrives once by ID, terminal state persists, and task ID resolves to the same parent WorkItem/child relation. |
| A2A-T03 | A2A-02 | Assembly returns only caller-allowed agent skills and budgeted fleet items. Revoke a scope, refresh card and dispatch, and verify removed skill plus no alternate route. Missing upstream assembly returns `UNAVAILABLE`. |
| A2A-T04 | A2A-03 | Invoke read, write and fleet call via A2A, MCP and HTTP with the same principal. Codes, effect gate, audit shape and registry digest agree. Unknown op/method and forged actor/tenant fields refuse without executing. |
| A2A-T05 | A2A-04, A2A-05 | Pause on a PLAN effect; inspect durable `input-required` event and safe preview, restart Arbora, sign confirmation as original human, consume fence once, observe exactly one effect and one linked audit outcome. |
| A2A-T06 | A2A-05 | Table-drive different human, service/agent token, foreign tenant, invalid signature, missing/revoked grant, altered op/params/pending call/parent-child relation, stale policy/digest, expired lease, replay, canceled task and concurrent confirm. All return a distinct stable refusal with zero extra effects. |
| A2A-T07 | A2A-04, A2A-05 | Trigger identity admin or live approval requiring console. A2A returns `STEP_UP_REQUIRED` and safe URL; A2A confirm refuses; same-human fresh MFA console flow succeeds after two-person rule where required. |
| A2A-T08 | A2A-06 | Audit reservation outage prevents effect. Simulate outcome write failure after effect: response is indeterminate with reconciliation handle; no rollback claim. Error bodies omit token, tenant and private actor values. |
| A2A-T09 | A2A-07 | Clean public clone with pinned published dependencies passes contract suite and package build; no private service or sibling tree. CI-provisioned local served test passes streaming/approval/restart on exact commit. |

Run `uv run pytest tests/a2a tests/api`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy arbora`, `uvx --from pre-commit==4.6.0 pre-commit run --all-files`, and `uv build --wheel --out-dir dist`. CCCC and KISS remain within configured limits, jscpd records zero new pairs, and Dupehound records no new clones. Capture exact commit, command, versions, result and public CI link in a local `evidence.md` before changing delivery to `ACCEPTED`.

## A2A streaming, push notifications and transition-history projection

| Test | Requirement | Setup and expected result |
|---|---|---|
| A2A-HT01 | A2A-H01, ARBORA-A2A-R009.1 | No authorities supplied: `A2AAgentCapabilities.from_wired_authorities()` returns all-false; `A2AAgentCapabilities()` default also all-false. Landed and proven by `tests/a2a/test_models.py::test_default_capabilities_are_all_false` and `::test_from_wired_authorities_with_none_stays_false`. |
| A2A-HT02 | A2A-H01, ARBORA-A2A-R009.1 | A conforming authority object for one capability is supplied: only that field is true, the other two stay false. Landed and proven by `tests/a2a/test_models.py::test_from_wired_authorities_advertises_only_what_is_wired` and `::test_from_wired_authorities_all_three_wired`. |
| A2A-HT03 | A2A-H01, ARBORA-A2A-R009.1 | A non-conforming object (missing the protocol's method) is supplied for any of the three authority kwargs: `from_wired_authorities` raises `TypeError`. No field is silently set true. Landed and proven by `tests/a2a/test_models.py::test_from_wired_authorities_refuses_non_conforming_object`. |
| A2A-HT04 | A2A-H02 | Planned projection tests must preserve event ordering and typed UNAVAILABLE on missing or stale events. Acceptance requires an owner-published AU task/tenant reader and real durable replay after restart. Scripted fixtures alone cannot close this producer dependency. |
| A2A-HT05 | A2A-H03 | With a scripted EG durable-kernel fixture, `tasks/get` with history requested returns exactly the fixture's transition ledger. (Open — depends on `ARBORA-A2A`.) |
| A2A-HT06 | A2A-H04 | No `A2ATransitionHistoryAuthority` wired, or the wired fixture authority raises on call: `tasks/get` history returns `A2ATransitionHistoryUnavailable` with a privacy-safe message and no history data. (Open.) |
| A2A-HT07 | A2A-H05 | Push target fails once then recovers: delivered once via the durable outbox, surviving a simulated process restart. A target that fails repeatedly past the outbox's configured attempt budget is dead-lettered and reported. (Open.) |
| A2A-HT08 | A2A-H06 | With the `ARBORA-A2A` dependency flag unset, composition refuses to wire a real streaming/push/history authority. Capability fields stay false regardless of attempted wiring. (Open.) |
| A2A-HT09 | A2A-H07 | Integration fixture exercises a chosen subset of streaming/push/history. A contract test asserts the Agent Card's advertised subset at that revision exactly matches what the fixture actually exercises. (Open.) |

Run `uv run pytest tests/a2a`, `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy arbora`, and `uvx --from pre-commit==4.6.0 pre-commit run --files <changed>` for this PR's `ARBORA-A2A-R009.1` slice (A2A-HT01–HT03). The remaining rows (A2A-HT04–HT09) require `ARBORA-A2A` and live AU/EG fixtures and stay open until implemented. Capture exact commit, command, versions and result in a local `evidence.md` before changing delivery to `ACCEPTED`.

## A2A context-budget tool-subset admission

| Test | Requirement | Setup and expected result |
|---|---|---|
| A2A-ADM-T01 | ARBORA-A2A-R016, ARBORA-A2A-R016.1 | Construct a `ToolSubsetAdmissionRequest` with a representative agent graph reference and `A2AContextBudget`. Call `admit_tool_subset`. Expect `admitted is False`, `admitted_tools == ()`, `refusal_reason == "EG_ASSEMBLE_UNAVAILABLE"`, and a non-empty `provenance` naming the unavailable EG operation. |
| A2A-ADM-T02 | ARBORA-A2A-R019 | For both the refused result in A2A-ADM-T01 and any future admitted result, assert the decision's `provenance` field is non-empty and, on refusal, `refusal_reason` is one of the typed enumeration values. |
| A2A-ADM-T03 | ARBORA-A2A-R017 (open) | Once an EG assembly client is injectable: a scripted committed `AgentAssemble` answer covering the request's agent graph and budget yields progress past `EG_ASSEMBLE_UNAVAILABLE`; a scripted abstention or unavailable answer still refuses with that same reason. |
| A2A-ADM-T04 | ARBORA-A2A-R018 (open) | Once wired: given a committed EG answer but an envelope lacking the allowed-tool-subset field, refuse with `ENVELOPE_LACKS_ALLOWED_TOOL_SUBSET`. Given both, admit with `admitted_tools` equal to the EG answer's subset and `provenance` naming the EG decision record and the signed envelope. |
| A2A-ADM-T05 | ARBORA-A2A-R020 | A scripted partial or stale upstream answer (fewer tools than the agent graph requires, or an expired decision record) refuses. It never reduces to a smaller admitted subset. |
| A2A-ADM-T06 | ARBORA-A2A-R021 | `uv run pytest tests/a2a/test_admission.py` passes from a fresh public clone with no external network, private sibling checkout, or live identity provider. |
| A2A-ADM-T07 | ARBORA-A2A-R016.2 | Run `tests/a2a/test_admission.py::test_request_requires_model_profile_and_task_class`; it must pass and bind to this row. |
| A2A-ADM-T08 | ARBORA-A2A-R016.3 | Run `tests/a2a/test_admission.py::test_admitted_decision_carries_harness_config_and_budget`; it must pass and bind to this row. |
| A2A-ADM-T09 | ARBORA-A2A-R016.4 | Run `tests/a2a/test_admission.py::test_refusal_reasons_are_closed_set`; it must pass and bind to this row. |
| A2A-ADM-T10 | ARBORA-A2A-R016.5 | Run `tests/a2a/test_routing.py::test_route_decision_carries_model_profile_and_task_class`; it must pass and bind to this row. |
| A2A-ADM-T11 | ARBORA-A2A-R017.1 | Run `tests/a2a/test_admission.py::test_decider_port_returns_typed_answer`; it must pass and bind to this row. |
| A2A-ADM-T12 | ARBORA-A2A-R017.2 | Run `tests/a2a/test_admission.py::test_admission_makes_one_engine_call`; it must pass and bind to this row. |
| A2A-ADM-T13 | ARBORA-A2A-R017.3 | Run `tests/a2a/test_admission.py::test_priority_is_set_from_principal_class`; it must pass and bind to this row. |
| A2A-ADM-T14 | ARBORA-A2A-R017.4 | Run `tests/a2a/test_admission.py::test_missing_budget_refuses_before_engine_call`; it must pass and bind to this row. |
| A2A-ADM-T15 | ARBORA-A2A-R017.5 | Run `tests/a2a/test_service_admission.py::test_send_message_refuses_without_admission`; it must pass and bind to this row. |
| A2A-ADM-T16 | ARBORA-A2A-R017.6 | Run `tests/a2a/test_admission_e2e.py::test_message_send_enqueues_envelope_with_harness_config`; it must pass and bind to this row. |
| A2A-ADM-T17 | ARBORA-A2A-R018.1 | Run `tests/a2a/test_authority_envelope.py::test_enqueue_passes_harness_config`; it must pass and bind to this row. |
| A2A-ADM-T18 | ARBORA-A2A-R018.2 | Run `tests/a2a/test_admission.py::test_envelope_lacking_harness_config_refuses`; it must pass and bind to this row. |
| A2A-ADM-T19 | ARBORA-A2A-R020.1 | Run `tests/a2a/test_admission.py::test_abstention_refuses_and_does_not_apply_default`; it must pass and bind to this row. |
| A2A-ADM-T20 | ARBORA-A2A-R020.2 | Run `tests/a2a/test_admission.py::test_unavailable_stale_or_partial_harness_answer_refuses`; it must pass and bind to this row. |
| A2A-ADM-T21 | ARBORA-A2A-R019.1 | Run `tests/a2a/test_admission.py::test_provenance_names_harness_decision_record`; it must pass and bind to this row. |
| A2A-ADM-T22 | ARBORA-A2A-R014.1 | Run `tests/a2a/test_agent_card.py::test_card_has_no_harness_field_before_admission_e2e`; it must pass and bind to this row. |
| A2A-HOLD-T01 | ARBORA-A2A-R005.3 | Run `tests/a2a/test_tool_action_admission.py::test_models_are_closed_and_frozen`; it must pass and bind to this row. |
| A2A-HOLD-T02 | ARBORA-A2A-R005.4 | Run `tests/a2a/test_tool_action_admission.py::test_admit_returns_engine_verdict_unchanged`; it must pass and bind to this row. |
| A2A-HOLD-T03 | ARBORA-A2A-R005.5 | Run `tests/a2a/test_approval_chain_served.py::test_request_sign_approve_execute_once_across_restart`; it must pass and bind to this row. |
| A2A-HOLD-T04 | ARBORA-A2A-R005.6 | Run `tests/a2a/test_tool_action_admission.py::test_each_refusal_reason_denies`; it must pass and bind to this row. |
| A2A-HOLD-T05 | ARBORA-A2A-R005.7 | Run `tests/a2a/test_tool_action_admission.py::test_audit_entry_names_decision_without_values`; it must pass and bind to this row. |
| A2A-HOLD-T06 | ARBORA-A2A-R005.8 | Run `tests/a2a/test_tool_action_admission_e2e.py::test_confirm_returns_engine_verdict_and_audit`; it must pass and bind to this row. |
| A2A-HOLD-T07 | ARBORA-A2A-R006.3 | Run `tests/a2a/test_held_item_admission.py::test_models_are_closed_and_frozen`; it must pass and bind to this row. |
| A2A-HOLD-T08 | ARBORA-A2A-R006.4 | Run `tests/a2a/test_held_item_admission.py::test_program_needs_distinct_verifier_and_required_passes`; it must pass and bind to this row. |
| A2A-HOLD-T09 | ARBORA-A2A-R006.5 | Run `tests/a2a/test_held_item_admission.py::test_confirm_dispatch_reaches_held_item_admitter`; it must pass and bind to this row. |
| A2A-HOLD-T10 | ARBORA-A2A-R006.6 | Run `tests/a2a/test_held_item_admission.py::test_each_refusal_leaves_item_held`; it must pass and bind to this row. |
| A2A-HOLD-T11 | ARBORA-A2A-R006.7 | Run `tests/a2a/test_held_item_admission.py::test_audit_entry_names_verdict_and_item`; it must pass and bind to this row. |
| A2A-HOLD-T12 | ARBORA-A2A-R006.8 | Run `tests/a2a/test_held_item_admission_e2e.py::test_confirm_admits_or_rejects_held_item`; it must pass and bind to this row. |

Run `uv run pytest tests/a2a/test_admission.py`, `uv run ruff check arbora/a2a/admission.py tests/a2a/test_admission.py`, `uv run ruff format --check arbora/a2a/admission.py tests/a2a/test_admission.py`, and `uv run mypy arbora/a2a/admission.py`. A2A-ADM-T03 and A2A-ADM-T04 remain open until the EG and AU dependencies (`MEDULLA-DECISION-ENGINE-R036`, `MERISTEM-CONTROL-R035`) are callable; this PR lands A2A-ADM-T01, A2A-ADM-T02, and A2A-ADM-T06 only. Capture exact commit, command, and result before changing delivery to `ACCEPTED`.

Approval acceptance prerequisites: ARBORA-A2A-R005.6 requires full R005.2 and the R006.2/R006.2.1 verified-caller bridge. The served tool-action fixture must refuse before these prerequisites exist. It must prove input-required/signature binding. It must cover replay, changed-params, different-human, expired and revoked-grant cases. R006.5/R006.8 must exercise a dedicated engine held-item port through shared invoke with Surface.A2A. Preserve all fences and assert zero calls to operator-console elevation.

The served confirm fixture rejects missing, unknown and mixed confirmation_kind variants. It routes tool_action and held_item through the same async invoke/authority/audit path. It refuses missing engine policy evidence without a local threshold fallback.

## Critique-gated output release (ARBORA-A2A-R022)


### Held-output refs source (ARBORA-A2A-R022.1)

- `tests/a2a/test_held_output_source.py::test_the_source_writes_the_held_node_and_the_decision_refs`: the held node id is `item_ref`, the sealing record is `engine_decision_ref`, and a replay writes nothing new.
- `tests/a2a/test_held_output_source.py::test_a_send_with_an_artifact_is_admitted_end_to_end` and `::test_a_critique_deny_keeps_the_output_held`: a send over the real `/a2a` route is admitted, and a rejected critique sends nothing.
- `tests/a2a/test_held_output_source.py::test_without_a_checklist_or_an_answer_no_refs_exist_and_the_output_stays_held`: no checklist or no answer yields no block.

### A waiting send without a critic (ARBORA-A2A-R022.3)

- `tests/test_real_boot.py::test_a_waiting_message_send_is_refused_before_a_run_starts`: over the served door the refusal names `message/stream`, no task is created, the card names the same method, and that method answers.
- `tests/a2a/test_send_refused.py`: the send is refused before admission; a send that does not wait and a tool task are not; a host with a critic admits the send.

## Non-blocking `message/send` (ARBORA-A2A-R001.6)

- `tests/a2a/test_nonblocking_send.py::test_non_blocking_send_outlives_the_client_read_timeout`: a 31 s turn over the served HTTP route answers in under 5 s and `tasks/get` follows it to `completed`.
- `tests/a2a/test_nonblocking_send.py::test_send_without_blocking_false_keeps_blocking`: absent, empty and `blocking: true` configurations answer completed.
- `tests/a2a/test_nonblocking_send.py::test_unknown_send_configuration_is_refused_before_admission`: an unknown configuration field creates zero tasks.

## Additional owner requirements

`ARBORA-A2A-R002.1` binds to `tests/a2a/test_tool_subset_carrier.py::test_the_native_run_plan_is_planned_with_the_subset_of_its_owner`.

`ARBORA-A2A-R002.2` binds to `tests/api/test_tool_subset_door_served.py::test_a_fleet_call_outside_the_run_subset_is_refused_before_dispatch`.

- `ARBORA-A2A-R001.2`: Future tests cover acceptance and refusals in requirements.md. Tests have not run.
- `ARBORA-A2A-R001.2.2.1`: `tests/a2a/test_run_own_session.py` starts a run with a token of two seconds and signs the person out. The run ends well. A disabled person, a lost right, a withdrawn delegation and the end of its time each refuse the next step. A run that waits goes on waiting. `tests/a2a/test_checkpoint_resume_served.py` takes a run up again as its owner. `tests/test_real_boot_run_delegation.py` does the same on a real engine with a slow model, also across a restart. `tests/acp/test_native_observer.py` shows the run to the person who started it, and to nobody else.
- `ARBORA-A2A-R001.2.2.4`: `tests/a2a/test_checkpoint_resume_served.py` ends an interrupted run and a run that nobody claimed, repeats no step and reads the reason back. `tests/a2a/test_run_worker.py` tries one lost renewal again. `tests/identity/test_restart_real_boot.py` kills arbora during the runs of two people on a real engine.
- `ARBORA-A2A-R001.2.2.5`: `tests/a2a/test_run_carried_rights.py` declares each right that the engine serves. An administrator starts a run, and the claims of the run hold its record alone. A run with few rights starts a helper: it gets no more, also when the person has more. A right that was lost since is not handed on. A run without its record does not begin, and one that is taken up again gets nothing wider. An older engine gets no delegation in a request of the person.
- `ARBORA-A2A-R001.2.2.6`: `tests/api/test_approved_work.py` sends calls of a run through the real pipeline and plan store. An ordinary call has the rights of the delegation. After the yes of another person the same call has those of the starter, once, and the record names who said yes. A later use of its session fails. A call that its handler makes further has the rights of the delegation, and so has a run that it starts. An approval that can not be read again sends nothing. A bypass, a payment and a read stay in the delegation. A change with a right that no run carries asks a person, and a read is refused by name.
- `ARBORA-A2A-R001.2.2`: `tests/a2a/test_checkpoint_resume_served.py` interrupts a run, reclaims it on a restarted host and resubscribes (no repeated step, gap-free cursor), and fails a run whose delegation was revoked with a final `failed` frame. `tests/a2a/test_agent_run_delegation_served.py` covers the one `agent_run` delegation record and the coded `DELEGATION_UNAVAILABLE` refusal of an engine that will not record it. It also covers the scopes of the record: what the run needs and its tools' scopes within both the token and the engine role, no other scope of the token, and the refusal that names the needed scopes. It covers the second try after a recorded delegation, the most scopes that tools may add, and the log line without the text of the message. `tests/test_real_boot_second_try.py` records a delegation and stops, sends the message again to a served host on a real engine, and finds the first record unchanged.
- `ARBORA-A2A-R001.2.2.3`: `tests/a2a/test_run_limit.py` exhausts the limit of a person and of a service, waits for the refill, repeats a message, and reads the refusal with its time to wait.
- `ARBORA-A2A-R001.2.1`: `tests/a2a/test_event_log.py` covers the sequence fence with two writers, replay from a cursor, the gap refusal and the redaction.

## Verified caller and shared invocation acceptance

Planned tests/a2a/test_verified_caller_bridge.py must start the actual A2A HTTP application and current authenticator.
Use the real AU GraphSession, caller_from_session projection and verify_current_from_session refresh.
Bind credentials at the request authentication boundary; an ambient synthetic session alone cannot qualify that boundary.
Assert exact actor and tenant preservation through request dispatch into the shared invocation pipeline.
Test absent, expired, revoked, wrong-tenant and unsupported actor credentials with zero authority and backend calls.
Do not relabel ai_agent or automated_service to satisfy the human/service projection.
Use read, write and fleet operations from the actual registry and compare A2A, MCP and HTTP scope/refusal behavior.
The fixture must prove InvokeServices is composed by the production serving path, not injected only into an isolated helper.
Returning a caller without reaching that path cannot close R006.2.

The compatibility probe used a synthetic human session and real AU/Arbora projection and refresh functions.
It observed HTTP 501 and JSON-RPC -32011 for arbora.op/invoke and arbora.plan/confirm, with zero authority calls.
Those results establish the current refusal and compatible session shape only.
They do not establish production credential binding, deployed service, TLS, engine execution or signed human approval.
Preserve every R005.2 input-required, signature, binding, expiry, revocation and replay acceptance case.
R001/R010 durable replay and host receipt/log acceptance remain pending under their respective owner contracts.

| Requirement | Planned test | Acceptance |
|---|---|---|
| ARBORA-A2A-R006.2.1.1 | `tests/a2a/test_verified_caller_bridge.py::test_http_retains_and_refreshes_verified_caller` | Preserve request-bound caller identity and refuse before downstream calls. |
| ARBORA-A2A-R006.2.2 | `tests/a2a/test_verified_caller_bridge.py::test_serving_composition_reaches_shared_invoke` (planned) | Production composition reaches shared invocation and proves operation-specific surface parity. |

## Detached signature validation

`ARBORA-A2A-R005.2.2`: use ephemeral test keys with real Ed25519 signatures. Verify canonical binding bytes and reject changed identities, params digest, human, expiry and inactive grant snapshots. Exercise the existing `/a2a` confirmation refusal with no composed authority. A valid signature is only cryptographic evidence. It cannot prove live pending state, key ownership, revocation freshness or one-time consumption.

### ARBORA-A2A-R010.1

`tests/a2a/test_terminal_event.py` exercises safe projection, producer binding refusals, post-read authority refresh and zero reads for unauthorized tasks. HTTP dispatch and MCP share the same service option. These injected consumer tests do not establish native replay or released dependency compatibility.

## Tool-task evidence boundaries

`ARBORA-A2A-R002.2.2.1` binds to `tests/a2a/test_tool_task.py`.
It tests one invocation using controlled dispatcher and fence ports.
`ARBORA-A2A-R002.2.2.2` binds to the native adapter contract and temporary-engine tests.
These cover session expiry, changed scope, exact claims, lease loss and refusal to reclaim started items.
`ARBORA-A2A-R002.2.3` binds to `tests/a2a/test_tool_task_served.py`. Its served tests exercise durable caller and request resolution, restart and uncertain-effect reconciliation through the host composition.
No test for the first two children substitutes for that acceptance.

`ARBORA-A2A-R002.2.3.1` binds to `tests/a2a/test_tool_task_requests.py` and
`tests/a2a/test_tool_task_request_native.py`. Controlled tests reject wrong
callers, locators, digests, sessions and excessive payloads.
The native fixture stores through the published EG blob and WorkItem methods, then closes the client.
It restarts that same temporary engine store without re-enrollment.
A fresh client resolves the exact request. This proves request-data persistence,
not durable credential recovery, queue dispatch or execution authorization.

`ARBORA-A2A-R002.2.3.2` binds to `tests/a2a/test_tool_task_served.py::test_bootstrap_starts_consumer_and_recovers_after_restart`. The same file proves the `/ready` report (`::test_bootstrap_starts_consumer_and_reports_ready`) and the host without the engine client (`::test_a_host_without_the_engine_client_starts_none_and_reports_unavailable`).


## Baseline native unary reads

`tests/a2a/test_native_task_reads.py` binds ARBORA-A2A-R001 to the native
WorkItem caller view. It covers owner/schema filters, bounded empty pages with opaque
continuations, and tenant/owner cursor fences. It also covers malformed and foreign-row refusals
and native millisecond timestamps. A fresh authority recovers replies from
existing terminal RunEvent payloads only after task authorization; wrong-run,
truncated and ambiguous payloads refuse. Terminal-receipt fixtures isolate their
separate opt-in reader. The real serving gate must also prove listing and reply
recovery after both EG and Arbora restart. Each authentication mode requires this proof.

Native bounded-output acceptance extends `test_real_anonymous_boot.py` through
explicit simulator-only prompt triggers. One emits exactly 65,536 astral Unicode
characters; another emits enough astral characters for terminal event JSON to
exceed 1 MiB. Actual A2A send/get and the native EG caller query must agree on the
complete valid reply. Otherwise, both must agree on native completion, a versioned
payload-error marker, and a typed unavailable reply. Unique model receipts bind each request to its
response. Only the model is simulated; this gate must not replace graph storage,
authentication, provisioning or A2A authority. An unselected binary skips honestly.

- `ARBORA-A2A-R005.2.3`: exercise exact human, tenant, session and key ownership. Cover expiry, revocation, revision races, source renewal without approval extension and absent owners after evaluator reconstruction. Assert only snapshot evidence results. No test claims atomic consumption or production authority.

- `ARBORA-A2A-R005.2.4`: use real ephemeral Ed25519 signatures to test registration bytes and field tampering. Prove that invalid proof cannot reach registration. Exercise unsupported published methods through the real generated validator. These tests do not prove native producer integration or served approval.


## 2026-10-23 current-main approval reconciliation

The original approval snapshot evaluator and explicit registration adapter are
rebased without replacing current-main caller-run credential lease or process
expiry/revocation refusal behavior. Snapshot evidence is never execution
authority; atomic pending approval consumption remains unimplemented.

The producer prerequisite is the reconciled EG identity source with its
Human-owner guard and freshly generated contract. Existing installed generated
methods may refuse these new operations; that refusal is not integration
success. Local unit fixtures qualify only their injected snapshot and proof
fixtures. Native producer, durable CAS, installed consumer and served signed
approval acceptance remain open until exact-source evidence is available.

`ARBORA-A2A-R005.2.5` owns the remaining full-chain acceptance, not the snapshot or registration fixtures. Run the actual installed native and served path from pending call through signed approval to one effect. Include restart and concurrent replay, changed parameters, foreign human or tenant, expiry, revocation and intervening authority changes. No test in this increment supplies that proof. The row remains open and confirmation stays refused.

## Planned test entries

Rows below name tests that are planned or only partly built. Each entry restates the planned test and its observation; the row's own verification cell holds the same test name.

| Test | Requirement | Planned test and expected observation |
|---|---|---|
| A2A-PL01 | ARBORA-A2A-R002.2.1 | No arbora-side test is possible against the current AU carrier contract. Verified by `tests/a2a/test_tool_subset_carrier.py::test_the_native_run_plan_is_planned_with_the_subset_of_its_owner`, which shows the filter reaches the harness field rather than being dropped. |
| A2A-PL02 | ARBORA-A2A-R005.2.1 | Test: `tests/a2a/test_grant_store.py::test_concurrent_consume_succeeds_once` (L2) runs 8 concurrent consumes against a control-lease double that keeps the engine revision compare-and-set and asserts one success. `::test_expired_and_revoked_grants_refuse` asserts the refusal codes. Served proof is `ARBORA-A2A-R005.2.5`. |
| A2A-PL03 | ARBORA-A2A-R011 | Test: `tests/a2a/test_transition_history.py::test_history_matches_engine_ledger_exactly` (L3) runs `tasks/get` against a loopback engine and asserts the entries equal the ledger, plus a foreign-tenant refusal. (planned: the named files do not exist yet) |
| A2A-PL04 | ARBORA-A2A-R012.3 | Test: `tests/a2a/test_transition_history.py::test_get_task_raises_typed_refusal_without_authority` (L2) covers the absent and the raising authority. |
| A2A-PL05 | ARBORA-A2A-R015 | Test: `tests/a2a/test_agent_card.py::test_served_card_matches_wired_authorities` (L3) compares the advertised set with the exercised set. |
| A2A-PL06 | ARBORA-A2A-R001.3 | Test: `tests/a2a/test_served_agent.py::test_context_survives_restart_and_list_is_caller_scoped` (served). It restarts between two turns, lists only the caller's contexts and refuses a foreign `contextId`. |
| A2A-PL07 | ARBORA-A2A-R001.4.1 | Test: `tests/a2a/test_event_cursor_served.py::test_stream_disconnect_and_resubscribe_from_a_mid_cursor_get_exactly_the_rest` (served). A resubscribe from a mid cursor replays exactly the tail. |
| A2A-PL08a | ARBORA-A2A-R001.5.1 | Test: `tests/a2a/test_inline_text_input.py::test_inline_text_files_are_bounded_and_oversize_creates_no_task` (served). |
| A2A-PL08 | ARBORA-A2A-R001.5.2 | Test: `tests/a2a/test_media_admission.py::test_capable_model_accepts_png_and_unknown_stale_oversize_create_no_task` (served). |
| A2A-PL09 | ARBORA-A2A-R001.5.3 | Test: `tests/a2a/test_media_admission.py::test_mismatched_signature_is_refused_with_zero_tasks` (served). |
| A2A-PL10 | ARBORA-A2A-R001.5.4 | Test: `tests/a2a/test_media_admission.py::test_request_byte_and_image_count_limits_refuse_with_reasons` (served). |
| A2A-PL11 | ARBORA-A2A-R001.5.5 | Test: `tests/a2a/test_media_admission.py::test_upload_reference_resolves_for_owner_and_refuses_foreign_expired_unknown` (served). |
| A2A-PL12 | ARBORA-A2A-R001.5.6 | Test: `tests/a2a/test_media_admission.py::test_card_media_limits_equal_enforced_limits` (served). |
| A2A-PL13 | ARBORA-A2A-R001.5.7 | Test: `tests/a2a/test_media_admission.py::test_run_request_carries_attachments_capability_and_fallback_mode` (served). |
| A2A-PL14 | ARBORA-A2A-R001.5.8 | Test: `tests/a2a/test_media_admission.py::test_png_message_send_reaches_run_request_end_to_end` (served). |
| A2A-PL09 | ARBORA-A2A-R001.7 | Test: `tests/a2a/test_peer_registry_served.py::test_register_refresh_list_delete_through_invoke` (served, HTTP and MCP) registers, refreshes, lists and removes a peer. It asserts both refusals and the revision history. It runs one cross-tenant negative case. |
| A2A-PL10 | ARBORA-A2A-R002.2.3.3 | Test: `tests/a2a/test_tool_task_consumer.py::test_revoked_or_expired_caller_makes_no_effect_and_is_acknowledged` (L2, controlled ports). |
| A2A-PL11 | ARBORA-A2A-R002.2.3.4 | Test: `tests/a2a/test_tool_task_consumer.py::test_crash_after_effect_reconciles_without_repeat` (L2, controlled ports). The dispatcher double counts one execution. |
| A2A-PL12 | ARBORA-A2A-R002.2.3.5 | Test: `tests/a2a/test_tool_task_consumer.py::test_duplicate_delivery_executes_once` (L2, controlled ports). |
| A2A-PL22 | ARBORA-A2A-R002.2.4 | Test: `tests/a2a/test_tool_task_card.py::test_card_lists_extension_only_when_composed_and_refuses_client_approval` (served). Test: `tests/a2a/test_tool_task_card.py::test_attestation_binds_task_record_and_digest` (L1). |
| A2A-PL13 | ARBORA-A2A-R013.1 | Test: `tests/a2a/test_push_delivery.py::test_registration_refuses_private_and_non_https_targets` (L2) and a cross-tenant refusal (L3). |
| A2A-PL14 | ARBORA-A2A-R013.2 | Test: `tests/a2a/test_push_delivery.py::test_failed_delivery_defers_then_dead_letters` (L2) asserts the delays and the dead-letter commit against a fake target. (planned: the named files do not exist yet) |
| A2A-PL15 | ARBORA-A2A-R013.3 | Test: `tests/a2a/test_agent_card.py::test_push_capability_follows_wired_worker` (L2). (planned: the named files do not exist yet) |
| A2A-PL16 | ARBORA-A2A-R013.4 | Test: `tests/a2a/test_push_delivery_served.py::test_push_survives_restart_and_dead_letters` (L3) against a real engine binary, with a cross-tenant refusal. |
| A2A-PL17 | ARBORA-A2A-R013.6 | Test: `tests/a2a/test_push_token_served.py` (L2). It asserts the refusal by name, a stored reference that is not resolved, the count at the start, the token at its own receiver alone, and a forged queue item. |
| A2A-PL17 | ARBORA-A2A-R016.6 | Test: `tests/a2a/test_model_profile_boundary.py::test_preference_allowed_disallowed_absent` (L2) covers the three cases against a scripted `Decide` that returns records shaped as the route family seals them; it proves Arbora's reading, not the engine's ranking. |
| A2A-PL18 | ARBORA-A2A-R023 | Test: `tests/a2a/test_routing.py::test_task_routes_through_a2a_route_decision` (L3) submits to a known graph and an unknown graph. It asserts dispatch and refusal against a loopback engine. |
| A2A-PL19 | ARBORA-A2A-R024 | Test: `tests/a2a/test_hub_federation_served.py::test_forward_respects_peer_scope` runs the forwarding against a loopback peer, the real peer registry and a recorded engine stream. |
| A2A-PL20 | ARBORA-A2A-R025 | Test: `tests/a2a/test_anonymous_send.py::test_text_only_plan_admitted_and_limited` and `::test_a_second_send_over_the_inflight_limit_is_refused_typed` (served HTTP over an in-process ASGI transport and a controlled engine client). |
| A2A-PL21 | ARBORA-A2A-R026 | Test: `tests/a2a/test_task_plan_validation.py::test_integer_task_ids_are_refused_typed_with_field_paths` (L2). |
| A2A-PL-FORK | ARBORA-A2A-R001.3.1 | Test: `tests/a2a/test_conversation_fork.py::test_fork_keeps_prefix_binds_lineage_replays_by_key_and_leaves_source_unchanged`. It forks an earlier turn, repeats the key, changes the text under the key and reads the source. |
| A2A-PL-R028 | ARBORA-A2A-R028 | Test: `tests/a2a/test_run_checkpoint_journal_served.py::test_effect_journal_and_revision_reads_through_the_door` and `tests/a2a/test_run_checkpoint_bench.py::test_revision_reads_and_journal_meet_the_latency_targets` (planned). |
| A2A-PL-R029 | ARBORA-A2A-R029 | Test: `tests/a2a/test_run_fork_served.py::test_fork_previews_executes_once_and_repeats_no_earlier_effect` and `tests/a2a/test_run_fork_bench.py::test_fork_of_a_12_step_run_reaches_its_first_step_within_the_target` (planned). |
| A2A-PL-R030 | ARBORA-A2A-R030 | Test: `tests/a2a/test_run_suspend_served.py::test_suspended_runs_hold_no_poll_and_resume_on_another_replica` and `tests/a2a/test_run_suspend_bench.py::test_one_thousand_suspended_runs_hold_zero_polls_and_renewals` (planned). |

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-A2A-R030` | ARBORA-A2A-R030 (a value that fails the interrupt schema refuses INTERRUPT_VALUE_INVALID). | n/a: the engine is a released dependency | ARBORA-A2A-R030 (the resume compare-and-set admits one winner). | ARBORA-A2A-R030 (a run killed between two steps resumes without repeating one). | ARBORA-A2A-R030 (a repeated key returns the stored result). | ARBORA-A2A-R030 (the deadline ends the run timed_out). | ARBORA-A2A-R030 (a caller without the approver role refuses ACCESS_DENIED). | n/a: an item without the new keys is not suspended |
| `ARBORA-A2A-R002.1` | n/a: the row refuses nothing | ARBORA-A2A-R002.2.1 (the harness field that carries the subset) | n/a: the subset is read once from the durable route | n/a: the run is admitted whole | n/a: re-dispatch re-reads the same route | n/a: no deadline of its own | ARBORA-A2A-R002.2 (the door refuses a call outside the subset) | n/a: no migration |
| `ARBORA-A2A-R002.2.1` | n/a: an empty subset leaves the plan unchanged | n/a: the harness is a released dependency | n/a: the plan is built once per run | n/a: the plan carries the whole subset or none | n/a: planning the same run yields the same subset | n/a: no deadline of its own | ARBORA-A2A-R002.2 (the door enforces the same subset) | n/a: no migration |
| `ARBORA-A2A-R001.2.2.1` | ARBORA-A2A-R001.2.2.1 (a claim that names no delegation refuses DELEGATION_INVALID) | ARBORA-A2A-R001.2.2.1 (an engine that does not answer refuses the next step) | n/a: one worker holds a run at a time | ARBORA-A2A-R001.2.2.4 (the end is stored although the last event is lost) | ARBORA-A2A-R001.2.2.4 (a failed write of the end is tried again) | ARBORA-A2A-R001.2.2.1 (the end of the delegation is a named reason) | ARBORA-A2A-R001.2.2.1 (a right taken away refuses the next step) | n/a: no migration |
| `ARBORA-A2A-R001.2.2.3` | n/a: the setting is typed and bounded | n/a: the count needs no dependency | ARBORA-A2A-R001.2.2.3 (one lock guards the count) | n/a: a refused run writes nothing | ARBORA-A2A-R001.2.2.3 (a repeated message does not count) | n/a: no deadline of its own | ARBORA-A2A-R001.2.2.3 (a run over the limit refuses RATE_LIMITED) | n/a: no state migrates |
| `ARBORA-A2A-R001.2.2.5` | ARBORA-A2A-R001.2.2.5 (a right that nobody declared is not carried) | ARBORA-A2A-R001.2.2.5 (an engine that does not answer lets no run begin) | n/a: each run has a record of its own | n/a: the record is written once before the item | ARBORA-A2A-R001.2.2 (a second try finds the record of the first) | ARBORA-A2A-R001.2.2.1 (the end of the delegation is a named reason) | ARBORA-A2A-R001.2.2.5 (a helper gets at most the rights of its run and of the person) | ARBORA-A2A-R001.2.2.5 (an older engine gets no delegation in a request) |
| `ARBORA-A2A-R001.2.2.6` | ARBORA-A2A-R001.2.2.6 (a read is refused with the name of the right) | ARBORA-A2A-R001.2.2.6 (an approval that can not be read again sends nothing) | ARBORA-OPS-R867.14 (one attempt uses the plan) | ARBORA-A2A-R001.2.2.6 (the session of the call ends when the call ends) | ARBORA-OPS-R867.2 (the used plan sends nothing again) | ARBORA-A2A-R001.2.2.1 (the end of the run bounds the call) | ARBORA-A2A-R001.2.2.6 (the starter's rights, never those of the person who said yes) | n/a: no migration |
| `ARBORA-A2A-R001.4.1` | ARBORA-A2A-R001.4.1 (a cursor ahead of the log refuses UNAVAILABLE) | ARBORA-A2A-R001.4.1 (no streaming authority refuses UNAVAILABLE) | ARBORA-A2A-R001.4.1 (a reader waits on the commit signal, never a sleep) | ARBORA-A2A-R001.4.1 (a mid-stream gap ends the stream with an error frame) | ARBORA-A2A-R001.4.1 (a resubscribe replays the events after its cursor) | ARBORA-A2A-R001.4.1 (a slow consumer gets a final error frame) | ARBORA-A2A-R001.4.1 (another tenant's task answers NOT_FOUND) | n/a: no state migrates |
| `ARBORA-A2A-R027.1` | ARBORA-A2A-R027.1 | n/a: covered by the dependency rows | ARBORA-A2A-R027.1 | n/a: the row reports the engine or connector answer unchanged | ARBORA-A2A-R027.1 | n/a: bounded by the limits of the row | ARBORA-A2A-R027.1 | n/a: no stored format of arbora changes |
| `ARBORA-A2A-R027.2` | ARBORA-A2A-R027.2 | n/a: covered by the dependency rows | ARBORA-A2A-R027.2 | n/a: the row reports the engine or connector answer unchanged | ARBORA-A2A-R027.2 | n/a: bounded by the limits of the row | ARBORA-A2A-R027.2 | n/a: no stored format of arbora changes |
| `ARBORA-A2A-R034` | ARBORA-A2A-R034 (an unknown limit refuses the admission) | ARBORA-A2A-R034 (a record that cannot be read refuses the call) | ARBORA-A2A-R034 (a narrower limit wins over an earlier one) | ARBORA-A2A-R034 (a run without its stored limits does not start) | ARBORA-A2A-R034 (a repeated admission keeps the first limits) | n/a: one check for each call | ARBORA-A2A-R034 (a limit never gives a right that the caller lacks) | ARBORA-A2A-R034 (a run from before the limits model has no limits field and runs with the rights of its caller) |
| `ARBORA-A2A-R034.1` | ARBORA-A2A-R034.1 (a wider limit in a follow-up is refused) | ARBORA-A2A-R034.1 (a record that cannot be read refuses the call) | ARBORA-A2A-R034.1 (two follow-ups are ordered by the revision of the record) | ARBORA-A2A-R034.1 (the run and its limits are written together) | n/a: a repeated read gives the same limits | n/a: one read for each call | ARBORA-A2A-R034.1 (a child run cannot get more than its parent) | n/a: covered by ARBORA-A2A-R034 |
| `ARBORA-A2A-R034.2` | ARBORA-A2A-R034.2 (an unknown name refuses the admission) | ARBORA-A2A-R034.2 (a catalog that cannot be read refuses the admission) | ARBORA-A2A-R034.2 (a tool that changes its name keeps its id) | n/a: covered by ARBORA-A2A-R034.1 | n/a: the resolver only reads | ARBORA-A2A-R034.2 (a list has at most 1,000 entries) | ARBORA-A2A-R034.2 (a name of another tenant is unknown) | n/a: covered by ARBORA-A2A-R034 |
| `ARBORA-A2A-R034.3` | ARBORA-A2A-R034.3 (an unknown profile refuses the admission) | ARBORA-A2A-R034.3 (a profile that cannot be read refuses the admission) | ARBORA-A2A-R034.3 (a change of the profile does not reach a running run) | n/a: covered by ARBORA-A2A-R034.1 | n/a: the version is fixed | n/a: one read at the admission | ARBORA-A2A-R034.3 (a profile that the caller may not use is refused) | n/a: covered by ARBORA-A2A-R034 |
| `ARBORA-A2A-R034.4` | ARBORA-A2A-R034.4 (a file with an unknown limit fails the build) | n/a: the build reads only the package | n/a: one build is one process | n/a: the bundle is replaced as a whole | n/a: the same input gives the same bundle | n/a: few files | n/a: the door checks each call | n/a: the bundle has the version of arbora |
| `ARBORA-A2A-R038` | ARBORA-A2A-R038 (a status that arbora does not know is a failure) | ARBORA-A2A-R038 (a run cut off at a bound is recorded as failed) | n/a: the end is a pure function of one result | n/a: the record and its reason are written as before | n/a: the same result gives the same end | ARBORA-A2A-R038 (each bound of the harness has its reason) | n/a: no new right | ARBORA-A2A-R038 (a completed run is handed on) |
| `ARBORA-A2A-R038.1` | n/a: the run is started as before | ARBORA-A2A-R038.1 (steps that can not be stored are not promised) | n/a: each run writes its own entry once | ARBORA-A2A-R038.1 (the refusal and the entry are written before the answer) | ARBORA-A2A-R038.1 (the same request again gives the same refusal) | ARBORA-A2A-R038 (each bound of the harness has its reason) | ARBORA-A2A-R038.1 (another person finds no run) | ARBORA-A2A-R038.1 (a completed run is given on) |
| `ARBORA-A2A-R038.3` | ARBORA-A2A-R038.3 (the same words of a connector are not believed) | ARBORA-A2A-R038.3 (another reason is not repeated) | ARBORA-A2A-R038.3 (parallel tools do not see each other) | n/a: a call refused this way has sent nothing | ARBORA-A2A-R038.3 (each try has a key of its own) | ARBORA-A2A-R038.3 (the tries have an end) | ARBORA-A2A-R038.3 (a run that may not act any more sends no second try) | n/a: nothing is stored |
| `ARBORA-A2A-R039` | ARBORA-A2A-R039 (another person gets no question) | ARBORA-A2A-R039 (unreadable records end no run as failed) | ARBORA-A2A-R039 (the state is read at each look) | ARBORA-A2A-R039 (a question decided meanwhile is not open) | ARBORA-A2A-R039 (the same question is kept once) | ARBORA-A2A-R039 (one read of the records at the end of a run) | ARBORA-A2A-R039 (at most 20 questions of one run) | n/a: a new key of the record |
| `ARBORA-A2A-R039.1` | ARBORA-A2A-R039.1 (one call without a known end) | ARBORA-A2A-R039.1 (the record can not be read) | n/a: the note is written once at the end of the run | ARBORA-A2A-R039.1 (the engine is away) | n/a: a repeated read says the same | n/a: no time is part of the rule. | ARBORA-A2A-R039.1 (only the person of the run reads it) | ARBORA-A2A-R039.1 (a run without the key reads as before) |
| `ARBORA-A2A-R040` | ARBORA-A2A-R040 (runs of other agents are left out) | ARBORA-A2A-R040 (an unreadable answer is named) | ARBORA-A2A-R040 (a run that still works is left out) | ARBORA-A2A-R040 (a question is shown as it stands now) | ARBORA-A2A-R040 (a used approval is not offered again) | ARBORA-A2A-R040 (the runs of a conversation are read in pages) | ARBORA-A2A-R040 (a bound for turns and text) | ARBORA-A2A-R040 (secrets are masked) |
| `ARBORA-A2A-R041` | ARBORA-A2A-R041 (a refusal wakes the run, planned) | ARBORA-A2A-R041 (an engine outage loses no decision, planned) | ARBORA-A2A-R041 (two decisions wake it once, planned) | ARBORA-A2A-R041 (a restart loses no waiting run, planned) | ARBORA-A2A-R041 (the call is made once, planned) | ARBORA-A2A-R041 (a waiting run holds no lease, planned) | ARBORA-A2A-R041 (the wait ends with the question, planned) | n/a: no stored format is read from before the row |
| `ARBORA-A2A-R049` | ARBORA-A2A-R049 (a coding agent that is not registered is refused, planned) | ARBORA-A2A-R049 (a missing program fails the step by name, planned) | ARBORA-A2A-R049 (two steps work in two copies, planned) | ARBORA-A2A-R049 (a cut step leaves the repository unchanged, planned) | ARBORA-A2A-R049 (the same step is not done twice, planned) | ARBORA-A2A-R049 (the budget ends the step, planned) | ARBORA-A2A-R049 (it reaches nothing that its person may not, planned) | ARBORA-A2A-R049 (agents without this setting work as before, planned) |
| `ARBORA-A2A-R042` | n/a: covered by the children | n/a: covered by the children | n/a: covered by the children | n/a: covered by the children | n/a: covered by the children | n/a: covered by the children | n/a: covered by the children | n/a: covered by the children |
| `ARBORA-A2A-R042.1` | ARBORA-A2A-R042.1 (an address that was removed is not found) | n/a: the card is made in the process | n/a: a read | n/a: a read | n/a: a read | n/a: one small document | ARBORA-A2A-R042.1 (the public card names no agent, planned) | n/a: no stored format changes |
| `ARBORA-A2A-R042.2` | ARBORA-A2A-R042.2 (an own field of arbora in the message is refused, planned) | ARBORA-A2A-R042.2 (an engine that does not answer is named, planned) | n/a: each call is one operation | n/a: the operation keeps its state | ARBORA-A2A-R042.2 (a repeated message is the same task, planned) | ARBORA-A2A-R042.2 (the limits of the operation hold, planned) | ARBORA-A2A-R042.2 (a missing right refuses each method, planned) | n/a: no stored format changes |
| `ARBORA-A2A-R042.3` | ARBORA-A2A-R042.3 (an unknown name is refused) | n/a: covered by the operation | n/a: covered by the operation | n/a: covered by the operation | n/a: covered by ARBORA-A2A-R042.2 | n/a: covered by the operation | n/a: covered by the operation | n/a: no stored format changes |
| `ARBORA-A2A-R042.4` | ARBORA-A2A-R042.4 (an answer of a foreign agent decides nothing, planned) | n/a: covered by ARBORA-A2A-R041 | ARBORA-A2A-R042.4 (two decisions count once, planned) | ARBORA-A2A-R042.4 (a restart keeps the waiting task, planned) | n/a: covered by ARBORA-A2A-R041 | ARBORA-A2A-R042.4 (the end of the question ends the wait, planned) | ARBORA-A2A-R042.4 (only the person of the run decides, planned) | n/a: no stored format changes |
| `ARBORA-A2A-R042.5` | ARBORA-A2A-R042.5 (an agent that is not registered is refused, planned) | ARBORA-A2A-R042.5 (a foreign agent that does not answer ends its step, planned) | n/a: one task for each step | ARBORA-A2A-R042.5 (a lost answer is told as unknown, planned) | ARBORA-A2A-R042.5 (a repeated step asks for the same task, planned) | ARBORA-A2A-R042.5 (the time limit of the step holds, planned) | ARBORA-A2A-R042.5 (no token of a person is sent, planned) | n/a: no stored format changes |
| `ARBORA-A2A-R042.6` | ARBORA-A2A-R042.6 (a wrong token is refused, planned) | ARBORA-A2A-R042.6 (a provider that does not answer is named, planned) | n/a: each call stands alone | n/a: nothing is written | n/a: nothing is written | n/a: no new limit | ARBORA-A2A-R042.6 (each way gives the rights of its person, planned) | n/a: no stored format changes |
| `ARBORA-A2A-R042.7` | n/a: a test over what the children refuse | ARBORA-A2A-R042.7 (a host that ends in the middle is named, planned) | n/a: one case at a time | n/a: the suite stores nothing | n/a: the suite stores nothing | n/a: no new limit | ARBORA-A2A-R042.7 (each host keeps its own rights, planned) | n/a: the suite stores nothing |
| `ARBORA-A2A-R043` | ARBORA-A2A-R043 (one refused agent starts nothing, and a cycle is refused) | ARBORA-A2A-R043 (a failed step ends what needs it) | ARBORA-A2A-R043 (independent agents work at once) | ARBORA-A2A-R043 (the answer names the missing steps) | ARBORA-A2A-R043 (the same step starts the same run) | ARBORA-A2A-R043 (a stop ends the tree) | ARBORA-A2A-R043 (each effect asks every run above) | ARBORA-A2A-R043 (an unreadable graph starts nothing) |
| `ARBORA-A2A-R043.1` | ARBORA-A2A-R043.1 (nothing is sent without an approval) | n/a: a fault of the read ends the step as any fault | n/a: one agent has one held call | ARBORA-A2A-R043.1 (a used plan is not sent again) | ARBORA-A2A-R043.1 (the plan is sent once) | ARBORA-A2A-R043.1 (a stop ends the wait) | ARBORA-A2A-R043.1 (a lost right ends the wait) | n/a: no stored format changes |
| `ARBORA-A2A-R043.2` | ARBORA-A2A-R043.2 (a step done by another agent fails, planned) | ARBORA-A2A-R043.2 (a connector that does not start fails its case by name, planned) | ARBORA-A2A-R043.2 (independent steps overlap, planned) | n/a: the test stores nothing | n/a: the test stores nothing | n/a: each run has the limits of every run | n/a: the rights are those of each run | n/a: the test stores nothing |
| `ARBORA-A2A-R043.3` | ARBORA-A2A-R043.3 (an unknown step is refused, planned) | ARBORA-A2A-R043.3 (an engine that does not answer starts nothing, planned) | n/a: each step is one item | ARBORA-A2A-R043.3 (a change between start and work is refused, planned) | ARBORA-A2A-R043.3 (the same step is the same item, planned) | n/a: no new limit | ARBORA-A2A-R043.3 (another agent than the pinned one is refused, planned) | n/a: items without the field start no step |
| `ARBORA-A2A-R043.4` | ARBORA-A2A-R043.4 (a wrong setting stops the start) | ARBORA-A2A-R043.4 (a missing or broken account starts nothing) | ARBORA-A2A-R043.4 (more parts than places all end) | ARBORA-A2A-R043.4 (a restart and a repeat count once) | ARBORA-A2A-R043.4 (a use that was not written is written with the next one) | ARBORA-A2A-R043.4 (the budget ends the tree and names itself) | ARBORA-A2A-R043.4 (no other writer reaches the account) | n/a: a run without a budget has no record |
| `ARBORA-A2A-R043.5` | ARBORA-A2A-R043.5 (a cycle is refused by its name, planned) | ARBORA-A2A-R043.5 (an engine that does not answer adds nothing, planned) | ARBORA-A2A-R043.5 (two requests at once give one next plan, planned) | ARBORA-A2A-R043.5 (a restart goes on with the grown graph, planned) | ARBORA-A2A-R043.5 (the same request adds its steps once, planned) | ARBORA-A2A-R043.5 (the budget of the tree holds, planned) | ARBORA-A2A-R043.5 (an added agent has no more rights than the one that asked, planned) | ARBORA-A2A-R043.5 (a run without added steps is read as before, planned) |
| `ARBORA-A2A-R043.6` | ARBORA-A2A-R043.6 (a refusal is not tried again, planned) | ARBORA-A2A-R043.6 (an unreadable record of calls ends the tries, planned) | n/a: one step has one try at a time | ARBORA-A2A-R043.6 (a call with an unknown end is not repeated, planned) | ARBORA-A2A-R043.6 (each try has an own key, planned) | ARBORA-A2A-R043.6 (the number of tries ends, planned) | ARBORA-A2A-R043.6 (a lost right ends the tries, planned) | n/a: no stored format changes |
| `ARBORA-A2A-R043.7` | ARBORA-A2A-R043.7 (a refusal of a person does not count, planned) | ARBORA-A2A-R043.7 (an unreadable mark refuses the start, planned) | ARBORA-A2A-R043.7 (two failing runs count as two, planned) | ARBORA-A2A-R043.7 (a restart keeps the mark, planned) | n/a: the mark is one value | ARBORA-A2A-R043.7 (the time of the mark ends, planned) | ARBORA-A2A-R043.7 (an administrator can lift the mark, planned) | n/a: an agent without a mark starts |
| `ARBORA-A2A-R043.8` | ARBORA-A2A-R043.8 (criteria of a wrong form refuse the start, planned) | ARBORA-A2A-R043.8 (a check that does not answer fails the step, planned) | n/a: one step has one result | n/a: the step ends before others begin | n/a: the check changes nothing | ARBORA-A2A-R043.8 (a result goes back once, planned) | ARBORA-A2A-R043.8 (a judgement approves nothing, planned) | n/a: a step without criteria works as before |
| `ARBORA-A2A-R043.9` | ARBORA-A2A-R043.9 (a model that nobody bound refuses the start, planned) | n/a: covered by ARBORA-OPS-R930.2 | n/a: each child is a run of its own | n/a: nothing more is written | n/a: the start has its own key | n/a: covered by ARBORA-OPS-R930.4 | ARBORA-A2A-R043.9 (a model that the person may not use is refused, planned) | n/a: a step without a wish works as before |
| `ARBORA-A2A-R001.2.4` | ARBORA-A2A-R001.2.4 (a worker without the lease writes nothing and is named) | ARBORA-A2A-R001.2.4 (a write without an answer is looked up) | ARBORA-A2A-R001.2.4 (two events at once are both kept) | ARBORA-A2A-R001.2.4 (the last event is stored after a failed write) | ARBORA-A2A-R001.2.4 (the end is told once) | n/a: one record for each event | n/a: covered by ARBORA-A2A-R001.2.1 | n/a: no stored format changes |
| `ARBORA-A2A-R001.2.5` | ARBORA-A2A-R001.2.5 (an event that is not stored ends the run) | ARBORA-A2A-R001.2.5 (a store that comes back takes the last event) | n/a: covered by ARBORA-A2A-R001.2.4 | ARBORA-A2A-R001.2.5 (the end stands in the record without any event) | ARBORA-A2A-R001.2.5 (the end is named) | n/a: one note for each run | n/a: covered by ARBORA-A2A-R001.2.1 | n/a: no stored format changes |
| `ARBORA-A2A-R043.10` | ARBORA-A2A-R043.10 (a step whose agent never began keeps its fault) | ARBORA-A2A-R043.10 (the wait breaks after the work was done) | n/a: one step has one agent | ARBORA-A2A-R043.10 (an interrupted agent names its calls) | ARBORA-A2A-R043.10 (the next agent reads that a call was sent) | n/a: a few calls of one run | n/a: covered by ARBORA-A2A-R043 | n/a: no stored format changes |
| `ARBORA-A2A-R043.11` | ARBORA-A2A-R043.11 (a text over the limit is refused with the limit) | ARBORA-A2A-R043.11 (a program that ends at a limit names it) | n/a: each program has its own text | n/a: a program is not taken up again | n/a: a repeated call is a new program | ARBORA-A2A-R043.11 (the text is read in parts) | n/a: covered by ARBORA-A2A-R043.4 | n/a: a new field in the answer |
| `ARBORA-A2A-R043.12` | n/a: covered by ARBORA-A2A-R043.11 | ARBORA-A2A-R043.12 (an engine without an answer is named, planned) | n/a: each program has its own text | n/a: a program is not taken up again | n/a: a repeated call is a new program | ARBORA-A2A-R043.12 (the engine names the parts, planned) | ARBORA-A2A-R043.12 (the decision has the rights of the person, planned) | n/a: no stored format changes |
| `ARBORA-A2A-R044` | ARBORA-A2A-R044 (a missing right refuses, planned) | n/a: an unreadable right refuses like a missing one | n/a: a read of one relation | n/a: a refused start leaves nothing | n/a: the key of the start is unchanged | n/a: no new limit | ARBORA-A2A-R044 (the role is judged at each start, planned) | n/a: no stored format is read from before the row |
| `ARBORA-A2A-R045` | ARBORA-A2A-R045 (a name is never chosen for) | ARBORA-A2A-R045 (an engine that does not answer starts nothing) | n/a: each request has one choice | ARBORA-A2A-R045 (the choice is recorded with the run) | ARBORA-A2A-R045 (the same key keeps its choice) | n/a: the bounds of the engine for a plan hold | ARBORA-A2A-R045 (only a person gets a choice) | n/a: no stored format changes |
| `ARBORA-A2A-R045.1` | n/a: the engine's answer is checked in ARBORA-A2A-R045 | n/a: covered by ARBORA-A2A-R045 | n/a: one record for each run | ARBORA-A2A-R045.1 (the reason is stored before the first step) | n/a: stored once with the run | ARBORA-A2A-R045.1 (a long list of candidates is cut and says so) | n/a: the record of a run has its own rights | n/a: a run without the field is read as before |
| `ARBORA-A2A-R045.2` | n/a: covered by ARBORA-A2A-R045 | n/a: covered by ARBORA-A2A-R045 | n/a: one choice for each run | n/a: covered by ARBORA-A2A-R045.1 | n/a: covered by ARBORA-A2A-R045 | n/a: no new limit | n/a: covered by ARBORA-A2A-R045 | n/a: no stored format changes |
| `ARBORA-A2A-R045.3` | ARBORA-A2A-R045.3 (parts that make no plan leave one agent) | ARBORA-A2A-R045.3 (a model that proposes nothing leaves one agent) | ARBORA-A2A-R045.3 (a request sent twice keeps one set of parts) | n/a: covered by ARBORA-A2A-R045.1 | ARBORA-A2A-R045.3 (the same key keeps its parts) | ARBORA-A2A-R045.3 (the steps that the operator allows bound the parts) | n/a: covered by ARBORA-A2A-R045 | n/a: no stored format changes |
| `ARBORA-A2A-R045.4` | ARBORA-A2A-R045.4 (an answer that names nobody is refused, planned) | n/a: covered by ARBORA-A2A-R045 | n/a: one question for each run | ARBORA-A2A-R045.4 (an open question survives a restart, planned) | ARBORA-A2A-R045.4 (the answer counts once, planned) | n/a: the question has its own end | ARBORA-A2A-R045.4 (only the person of the run answers, planned) | n/a: no stored format changes |
| `ARBORA-A2A-R045.5` | ARBORA-A2A-R045.5 (an unknown reference and other words are refused) | ARBORA-A2A-R045.5 (an agent that can not be checked now refuses for the moment) | n/a: each plan has a key of its own | ARBORA-A2A-R045.5 (a plan that can not be kept shows nothing) | ARBORA-A2A-R045.5 (the same key is the same run, also after the end of the plan) | ARBORA-A2A-R045.5 (each new plan clears old ones) | ARBORA-A2A-R045.5 (the plan of another person is not found) | n/a: no stored format changes |
| `ARBORA-A2A-R046` | ARBORA-A2A-R046 (a reference to a call that does not exist is marked, planned) | ARBORA-A2A-R046 (unreadable records mark the answer as not checked, planned) | n/a: one answer for each run | n/a: the answer is written at the end | n/a: the check changes nothing | n/a: the bound of the answer is unchanged | ARBORA-A2A-R046 (a call of another run is no source, planned) | n/a: an older answer has no references |
| `ARBORA-A2A-R046.1` | n/a: the lines are made from records | ARBORA-A2A-R046.1 (unreadable records are said in a line of their own, planned) | n/a: one end for each run | ARBORA-A2A-R046.1 (a restart keeps the lines, planned) | n/a: written once with the end | ARBORA-A2A-R046.1 (many lines are cut with their number, planned) | ARBORA-A2A-R046.1 (a private item is not named, planned) | n/a: an ended run is read as before |
| `ARBORA-A2A-R046.2` | ARBORA-A2A-R046.2 (a write without a call is refused, planned) | ARBORA-A2A-R046.2 (unreadable records refuse the write, planned) | n/a: one write for each call | n/a: a refused write leaves nothing | ARBORA-A2A-R046.2 (a repeated write is stored once, planned) | n/a: no new limit | ARBORA-A2A-R046.2 (a call of another run is refused, planned) | n/a: stored values stay as they are |
| `ARBORA-A2A-R047` | ARBORA-A2A-R047 (a result of a wrong form is asked anew, planned) | ARBORA-A2A-R047 (an unreadable earlier run is asked anew, planned) | n/a: the earlier runs have ended | n/a: the earlier runs do not change | n/a: covered by the start | ARBORA-A2A-R047 (the bound of the earlier turns holds, planned) | ARBORA-A2A-R047 (results of another person are never used, planned) | n/a: a run without a graph gives its answer only |
| `ARBORA-A2A-R048` | ARBORA-A2A-R048 (a door that is named by the caller is not believed, planned) | n/a: covered by the operation | n/a: each request is one run | n/a: covered by the operation | ARBORA-A2A-R048 (the key of each door gives one run, planned) | n/a: no new limit | ARBORA-A2A-R048 (each door gives the rights of its person, planned) | n/a: an older record reads `unknown` |
| `ARBORA-A2A-R050` | ARBORA-A2A-R050 (an address with one other letter waits, planned) | ARBORA-A2A-R050 (without the approvals the call is refused, planned) | ARBORA-A2A-R050 (two calls with an address have a question each, planned) | ARBORA-A2A-R050 (a run that was put aside sends the call once, planned) | ARBORA-A2A-R050 (the yes covers one call, planned) | ARBORA-A2A-R050 (past the number of addresses from one origin one question comes, planned) | ARBORA-A2A-R050 (the facts of one person are never those of another, planned) | ARBORA-A2A-R050 (a record without the facts counts as a private read, planned) |
| `ARBORA-A2A-R051` | ARBORA-A2A-R051 (a wrong declaration refuses the workflow, planned) | ARBORA-A2A-R051 (without the engine the step ends with its fault, planned) | n/a: a declaration does not change in a run | ARBORA-A2A-R051 (a resumed run keeps its version, planned) | ARBORA-A2A-R051 (an alternative is taken once for a fault, planned) | n/a: no limit of its own | ARBORA-A2A-R051 (a refusal by a right is never gone around, planned) | ARBORA-A2A-R051 (a workflow without the field has no alternative, planned) |
| `ARBORA-A2A-R051.1` | ARBORA-A2A-R051.1 (an unknown code is a refusal) | ARBORA-A2A-R051.1 (a source that is down is named) | n/a: each port asks for one run | n/a: nothing is kept | ARBORA-A2A-R051.1 (a write with an unknown end is named so) | n/a: one call | ARBORA-A2A-R051.1 (a refused read is never told as a fault) | ARBORA-A2A-R051.1 (each port that is bound stands in the list) |
| `ARBORA-A2A-R001.8` | ARBORA-A2A-R001.8 (a time of zero or less is refused at the start) | ARBORA-A2A-R001.8 (the run reaches its end without its caller) | ARBORA-A2A-R001.8 (a run inside a run waits without a limit) | ARBORA-A2A-R001.8 (the client goes away) | n/a: the record of the run is that of ARBORA-A2A-R001.6 | ARBORA-A2A-R001.8 (one timer for each waiting call) | n/a: the rights are those of the start | n/a: no stored form |
| `ARBORA-A2A-R001.10` | n/a: arbora writes the record itself | ARBORA-A2A-R001.10 (a write without an answer is made again and read back) | ARBORA-A2A-R001.10 (the records of one run keep their order) | n/a: the hold of ARBORA-A2A-R001.2.2.4 ends the run | ARBORA-A2A-R001.10 (an end that is sent again is one request) | ARBORA-A2A-R001.10 (a run waits for its own records only) | n/a: the rights are those of the run | n/a: no stored form |
| `ARBORA-A2A-R001.11` | n/a: the hold is the engine's own record | ARBORA-A2A-R001.11 (a renewal without an answer is tried again) | n/a: a claim names one holder | n/a: the hold of ARBORA-A2A-R001.2.2.4 ends the run | ARBORA-A2A-R001.11 (a renewal that arrives twice moves the same hold) | ARBORA-A2A-R001.11 (other waiting work does not delay it) | n/a: no new right | n/a: no new record |
| `ARBORA-A2A-R006.3` | ARBORA-A2A-R006.3 (an unknown field, item kind or digest form fails the model) | n/a: the model needs no dependency | n/a: a frozen value | n/a: the model is built whole or not at all | n/a: parsing the same request gives the same value | n/a: no deadline of its own | ARBORA-A2A-R006.5 (the dispatcher checks the signed authority) | n/a: no state migrates |
| `ARBORA-A2A-R006.5` | ARBORA-A2A-R006.3 (the model refuses a malformed request) | ARBORA-A2A-R006.5 (a host without an admitter refuses ENGINE_UNAVAILABLE) | ARBORA-A2A-R006.5 (the grant is consumed once, so one of two confirmations runs) | ARBORA-A2A-R006.5 (a refusal after the grant is consumed runs no effect) | ARBORA-A2A-R006.5 (a repeated confirmation finds the grant consumed) | ARBORA-A2A-R006.6 (an engine that does not answer in time refuses ENGINE_UNAVAILABLE) | ARBORA-A2A-R006.5 (the signature binds the person, the tenant and the pending call) | n/a: no state migrates |
| `ARBORA-A2A-R022.3` | n/a: the row reads no new input | ARBORA-A2A-R022.3 (a host without a critic refuses OUTPUT_REVIEW_UNAVAILABLE) | n/a: the composition of a host is fixed | ARBORA-A2A-R022.3 (the refusal comes before any task exists) | n/a: a repeated send gets the same refusal | n/a: no deadline of its own | ARBORA-A2A-R022.3 (another caller gets -32001 for a task that is not his) | n/a: no state migrates |
| `ARBORA-A2A-R022.5` | ARBORA-A2A-R022.5 (arguments that are no object show no value) | ARBORA-A2A-R022.5 (a catalog that does not answer shows names only) | n/a: a call has one set of secrets | ARBORA-A2A-R022.5 (a cut run has only masked events) | ARBORA-A2A-R022.5 (a repeated event is the masked one) | ARBORA-A2A-R022.5 (more than 8,192 secret texts show no text) | ARBORA-A2A-R022.5 (two calls at the same moment share no secret) | ARBORA-A2A-R022.5 (an event that was stored before keeps its form) |
| `ARBORA-A2A-R022.5.1` | ARBORA-A2A-R022.5.1 (a mark that is no yes or no refuses the entry) | ARBORA-A2A-R022.5.1 (a catalog that does not answer keeps the mark of the entry) | n/a: the mark is read at each call | n/a: the mark is part of the configuration | n/a: the mark changes nothing | n/a: a mark has no size | n/a: the mark is read only | ARBORA-A2A-R022.5.1 (a server without a mark is named in the status) |
| `ARBORA-A2A-R024` | ARBORA-A2A-R024 (a topic outside the scope refuses TOPIC_NOT_IN_SCOPE) | ARBORA-A2A-R024 (a host without a transport refuses TRANSPORT_UNAVAILABLE) | ARBORA-A2A-R024 (the effect journal admits one forward for each idempotency key) | ARBORA-A2A-R024 (a reply that cannot be appended answers INDETERMINATE with effect_applied) | ARBORA-A2A-R024 (a second call with the same key forwards nothing) | ARBORA-A2A-R024 (after a time-out the message is not sent again and the answer is INDETERMINATE) | ARBORA-A2A-R024 (a peer of another tenant is PEER_UNKNOWN, and a wider peer scope is refused) | n/a: no state migrates |
| `ARBORA-A2A-R005.3` | ARBORA-A2A-R005.3 (a missing, unknown or mixed kind refuses CONFIRMATION_KIND_INVALID) | n/a: the model needs no dependency | n/a: a frozen value | n/a: the model is built whole or not at all | n/a: parsing the same request gives the same value | n/a: no deadline of its own | ARBORA-A2A-R005.5 (the dispatcher checks the signed authority) | n/a: no state migrates |
| `ARBORA-A2A-R006.6` | ARBORA-A2A-R006.3 (the model refuses a malformed request) | ARBORA-A2A-R006.6 (an engine that can not be reached refuses ENGINE_UNAVAILABLE) | ARBORA-A2A-R006.5 (the grant is consumed once) | ARBORA-A2A-R006.6 (an audit entry that can not be reserved refuses AUDIT_UNAVAILABLE) | ARBORA-A2A-R006.5 (a repeated confirmation finds the grant consumed) | ARBORA-A2A-R006.6 (an engine that does not answer in time refuses ENGINE_UNAVAILABLE) | ARBORA-A2A-R006.5 (the signature binds the person and the tenant) | n/a: no state migrates |

## Row test entries

- `ARBORA-A2A-R001.4.1`: `tests/a2a/test_event_cursor_served.py::test_stream_disconnect_and_resubscribe_from_a_mid_cursor_get_exactly_the_rest` (served): a stream, a disconnect and a resubscribe from a mid cursor return exactly the rest.
| `ARBORA-A2A-R028` | ARBORA-A2A-R028: a revision below 1 or a limit above 64 fails the params model | ARBORA-A2A-R028: a pin without `RecordEffectReceipt` refuses `EFFECT_JOURNAL_UNAVAILABLE` | ARBORA-A2A-R028: a replica that lost its lease gets the engine fence refusal and runs no effect | ARBORA-A2A-R028: a crash between effect and receipt leaves `Started` and the resume refuses `EFFECT_UNCERTAIN` | ARBORA-A2A-R028: a repeated `begin` returns the recorded phase | ARBORA-A2A-R028: a read over 1 MiB is refused by the engine bound | ARBORA-A2A-R028: a foreign tenant refuses `ACCESS_DENIED` | ARBORA-A2A-R028: additive operations; no stored shape changes |
| `ARBORA-A2A-R029` | ARBORA-A2A-R029: a patch over 64 KiB or a non-object refuses `FORK_PATCH_INVALID` | ARBORA-A2A-R029: a pin without `ForkRunCheckpoint` refuses `UNAVAILABLE` naming the method | ARBORA-A2A-R029: two executions of one key advance one machine by compare-and-set | ARBORA-A2A-R029: a crash after `seeded` resumes to `started` at the retry | ARBORA-A2A-R029: one key binds one source, revision and patch | ARBORA-A2A-R029: an expired plan lease refuses and the preview is re-run | ARBORA-A2A-R029: scope `work:write`, tenant of the source run, approval policy | ARBORA-A2A-R029: a new KV namespace; rollback leaves unused records |
| `ARBORA-A2A-R030` | ARBORA-A2A-R030: a value outside the schema refuses `INTERRUPT_VALUE_INVALID` | ARBORA-A2A-R030: no checkpoint store refuses to suspend and the run ends `failed` | ARBORA-A2A-R030: two resumes: one wins by compare-and-set, the other `INTERRUPT_NOT_SUSPENDED` | ARBORA-A2A-R030: a crash after the resume record and before the claim is picked by the reclaim candidates | ARBORA-A2A-R030: one key binds one interrupt and one value digest | ARBORA-A2A-R030: the deadline ends the run `timed_out` | ARBORA-A2A-R030: approver role, signed grant, tenant equality | ARBORA-A2A-R030: new metadata keys; an item without them is not suspended |

## Row test entries

- `ARBORA-A2A-R028`:
  - Tests: new: `tests/a2a/test_run_checkpoint_journal_served.py::test_effect_journal_and_revision_reads_through_the_door` and new: `tests/a2a/test_run_checkpoint_bench.py::test_revision_reads_and_journal_meet_the_latency_targets`. (planned)
  - Fixture: `run_checkpoints_64x64k`, one run with 64 retained revisions of 64 KiB each, published through the real `EngineHostCheckpoint` against the pinned engine binary; a stub tool that counts executions; a 24-core x86 host class for the bench.
  - Asserts: the MCP `ask` of `runs.checkpoints` lists 64 revisions in order with digests equal to the published digests and `find(intent="list the checkpoints of this run")` lists both operations; `runs.checkpoint.get` returns the content whose digest equals `payload_digest`; the list p95 over 200 calls is at most 40 ms and the get p95 at most 25 ms; after a kill between the effect and the receipt the resumed run runs the effect at the stub tool 0 additional times when the receipt is resolved; the journal adds at most 3 ms p95 per effect over the engine method time; the test writes the receipt `a2a_run_checkpoint.json` through the helper new: `tests/_receipt.py` with each number, its unit, the fixture name and the hardware class. (planned)
  - Negative: a caller of another tenant refuses `ACCESS_DENIED` with the body of an absent run; revision 65 of a run that published 80 refuses `RUN_REVISION_PRUNED`; revision 99 of a run with 80 refuses `RUN_REVISION_UNKNOWN`; an engine pin without `RecordEffectReceipt` refuses `EFFECT_JOURNAL_UNAVAILABLE` and binds no journal.
- `ARBORA-A2A-R029`:
  - Tests: new: `tests/a2a/test_run_fork_served.py::test_fork_previews_executes_once_and_repeats_no_earlier_effect` and new: `tests/a2a/test_run_fork_bench.py::test_fork_of_a_12_step_run_reaches_its_first_step_within_the_target`. (planned)
  - Fixture: `run_12_steps`, a completed 12-step run whose steps each call a counting stub tool, checkpointed after every step; one revision selected after step 7; a state patch that replaces the output of step 7.
  - Asserts: the preview names steps 1 to 7 as kept and steps 8 to 12 with their tools as `will_run` and the patch digest; execute with the `plan_ref` returns `new_run_id` and lineage `{source_run_id, revision: 7}`; the stub tool count for steps 1 to 7 is 0 during the fork and each of steps 8 to 12 runs once; the source head digest is unchanged; killing the host after `seeded` and retrying the key reaches `started` without a second WorkItem; first step event p95 over 50 forks is at most 400 ms; the test writes the receipt `a2a_run_fork.json` through the helper new: `tests/_receipt.py` that `ARBORA-A2A-R028` adds. (planned)
  - Negative: execute without approval where the policy holds the plan refuses `APPROVAL_REQUIRED`; revision 999 refuses `RUN_REVISION_UNKNOWN`; a 65 KiB patch refuses `FORK_PATCH_INVALID`; a revision in phase `step_inflight` refuses `FORK_REVISION_NOT_FORKABLE`; a changed patch under the preview digest refuses `STALE_REVISION`; the same key with another patch refuses `IDEMPOTENCY_CONFLICT`.
- `ARBORA-A2A-R030`:
  - Tests: new: `tests/a2a/test_run_suspend_served.py::test_suspended_runs_hold_no_poll_and_resume_on_another_replica` and new: `tests/a2a/test_run_suspend_bench.py::test_one_thousand_suspended_runs_hold_zero_polls_and_renewals`. (planned)
  - Fixture: `suspended_1000`, 1,000 runs each stopped at an interrupt node with a schema requiring a string field `answer`; two host replicas over one engine; a counting stub tool before the interrupt; `process_run_50_kill_points`, a process run with an approval step killed at 50 seeded points; an injected clock.
  - Asserts: after all 1,000 runs suspend the counters `arbora_broker_polls_total` and `arbora_lease_renewals_total` stay at 0 per second over a 60 s window; `runs.resume` presented to replica B resumes a run suspended by replica A and its first step starts in at most 500 ms p95; the A2A task shows `input-required` with the payload and the resume message carries the value; the stub tool count before the interrupt stays 1 after resume; each of the 50 kill points of the process run resumes with every completed step executed once; `runs.suspended` at limit 100 over the 1,000 suspended runs answers p95 <= 60 ms, lists each open interrupt once with `may_resume` true for an approver, and after a resume the next call with the returned cursor lists that interrupt in `resolved` and not in `items`; the receipt `a2a_run_suspend.json` is written through the helper new: `tests/_receipt.py` that `ARBORA-A2A-R028` adds. (planned)
  - Negative: a value without `answer` refuses `INTERRUPT_VALUE_INVALID` and the run stays suspended; a second resume refuses `INTERRUPT_NOT_SUSPENDED`; an interrupt of an older revision refuses `INTERRUPT_STALE`; an unsigned resume refuses `INVALID_SIGNATURE`; a replayed grant refuses `GRANT_REPLAYED`; a caller without the approver role refuses `ACCESS_DENIED`; `runs.suspended` of another tenant lists none of these runs and a cursor of another tenant refuses `ACCESS_DENIED`.

## Owner rows filed for the 3.3.7 seams

Each entry names the test that proves the row Outcome.

- `ARBORA-A2A-R027.1`: `tests/a2a/test_run_stall.py::test_snapshot_carries_the_seven_facts_and_resets_the_failed_call_counter` (new: `tests/a2a/test_run_stall.py`) (L2, planned) proves the Outcome.
  - Tests: `tests/a2a/test_run_stall.py::test_snapshot_carries_the_seven_facts_and_resets_the_failed_call_counter`
  - Fixture: `liveness_two_runs`, an injected clock and the note sequence: run A acts at 1000, commits at 2000, fails two calls, then succeeds one; run B holds for approval and a tick gap of 9000 ms.
  - Asserts: run A snapshot at 5000 reads `last_act_ms` 1000, `last_commit_ms` 2000 and `consecutive_failed_calls` 0 after the success; run B reads `hold_active` true and `suspend_gap_ms` 9000; `drop` removes the record.
  - Negative: a snapshot of an unknown run id returns zero timestamps and no exception; the eleventh thousand run is not tracked and the gauge stays 10000.
- `ARBORA-A2A-R027.2`: `tests/a2a/test_run_stall.py::test_a_stalled_verdict_requests_one_stop_and_a_healthy_or_refused_answer_changes_nothing` (new: `tests/a2a/test_run_stall.py`) (L3, planned) proves the Outcome.
- `ARBORA-A2A-R034`: planned L4 `tests/integration/test_run_limits.py::test_each_limit_holds_for_each_way_in`. Refusal: L1 `tests/a2a/test_run_limit_refused.py::test_the_a2a_door_refuses_a_limit`, for each field and each way in.
- `ARBORA-A2A-R034.1`: planned L4 `tests/integration/test_run_limits.py::test_the_limits_hold_after_a_restart_and_in_a_follow_up`.
- `ARBORA-A2A-R034.2`: planned L3 `tests/integration/test_run_limits.py::test_an_empty_list_allows_nothing_and_an_unknown_name_is_refused`.
- `ARBORA-A2A-R034.3`: planned L4 `tests/integration/test_run_limits.py::test_a_profile_run_uses_the_instructions_of_its_version`.
- `ARBORA-A2A-R034.4`: planned L4 `tests/integration/test_run_limits.py::test_each_generated_agent_call_is_accepted`.
- `ARBORA-A2A-R038`: L3 `tests/a2a/test_run_ends.py::test_a_run_cut_off_at_a_bound_is_recorded_as_failed`.
- `ARBORA-A2A-R038.1`: L3 `tests/api/test_process_ops_served.py::test_a_reject_ends_the_run_and_skips_the_dependents`.
- `ARBORA-A2A-R038.3`: L3 `tests/mcp_server/test_patient_calls.py::test_a_run_waits_and_the_model_gets_the_answer`.
- `ARBORA-A2A-R039`: L1 `tests/a2a/test_run_questions.py::test_the_state_follows_what_became_of_the_questions`.
- `ARBORA-A2A-R039.1`: L1 `tests/a2a/test_run_questions.py::test_a_run_whose_calls_are_not_known_needs_a_look`.
- `ARBORA-A2A-R040`: L1 `tests/a2a/test_run_history.py::test_only_ended_runs_of_the_same_agent_before_this_one_are_told`.
- `ARBORA-A2A-R041`: L2 `tests/a2a/test_run_waits_for_a_person.py::test_the_approved_call_runs_once_and_the_run_goes_on` (planned).
- `ARBORA-A2A-R049`: L4 `tests/a2a/test_external_coding_step.py::test_a_coding_agent_does_a_step_in_its_own_copy` (planned).
- `ARBORA-A2A-R042`: L4 `tests/a2a/test_one_address.py::test_every_method_of_the_card_works_and_no_other` (planned).
- `ARBORA-A2A-R042.1`: L2 `tests/a2a/test_one_address.py::test_the_card_names_what_is_served_and_no_agent_in_public`; L4 `tests/test_real_boot_one_a2a_address.py::test_the_served_applications_have_one_a2a_address_and_one_card`.
- `ARBORA-A2A-R042.2`: L2 `tests/a2a/test_one_address.py::test_no_method_goes_past_its_operation` (planned).
- `ARBORA-A2A-R042.3`: L4 `tests/scenarios/test_choice_real_boot.py::test_a_plain_question_runs_the_graph_that_was_shown`.
- `ARBORA-A2A-R042.4`: L4 `tests/a2a/test_one_address.py::test_a_waiting_task_goes_on_and_no_agent_answers_for_the_person` (planned).
- `ARBORA-A2A-R042.5`: L4 `tests/a2a/test_peer_step.py::test_a_foreign_agent_does_a_step_and_is_cancelled_with_the_tree` (planned).
- `ARBORA-A2A-R042.6`: L4 `tests/a2a/test_one_address.py::test_the_three_ways_to_sign_in_serve_the_same_methods` (planned).
- `ARBORA-A2A-R042.7`: L5 `tests/scenarios/test_two_arboras.py::test_one_arbora_works_for_another_and_for_the_official_client` (planned).
- `ARBORA-A2A-R043`: L2 `tests/a2a/test_agent_steps.py::test_each_step_is_done_by_its_own_agent_as_a_run_of_its_own`.
- `ARBORA-A2A-R043.1`: L1 `tests/mcp_server/test_step_approval.py::test_the_approved_plan_is_sent_once_and_its_answer_goes_to_the_model`.
- `ARBORA-A2A-R043.2`: L4 `tests/scenarios/test_use_case_agents.py::test_the_expected_agents_are_the_agents_that_ran` (planned).
- `ARBORA-A2A-R043.3`: L4 `tests/a2a/test_plan_step_real_engine.py::test_the_engine_starts_only_the_steps_of_the_admitted_plan` (planned).
- `ARBORA-A2A-R043.4`: L4 `tests/fleet/test_tree_budget_real_engine.py::test_two_processes_and_a_restart_never_spend_more_than_the_budget` and `test_no_other_writer_reaches_the_account`; L2 `tests/fleet/test_tree_budget.py`; L4 `tests/scenarios/test_tree_budget_real_boot.py` (a run with the rights of its person neither names nor raises a budget).
- `ARBORA-A2A-R043.5`: L4 `tests/a2a/test_graph_growth.py::test_a_graph_grows_by_admitted_steps_and_shows_added_changes` (planned).
- `ARBORA-A2A-R043.6`: L2 `tests/a2a/test_step_tries.py::test_a_step_is_tried_again_only_when_it_changed_nothing` (planned).
- `ARBORA-A2A-R043.7`: L2 `tests/a2a/test_failing_agent.py::test_an_agent_that_keeps_failing_is_named_and_not_started` (planned).
- `ARBORA-A2A-R043.8`: L2 `tests/a2a/test_step_criteria.py::test_a_result_that_fails_its_criteria_reaches_no_other_step` (planned).
- `ARBORA-A2A-R043.9`: L2 `tests/a2a/test_step_model.py::test_each_step_has_its_own_model_and_reasoning_level` (planned).
- `ARBORA-A2A-R001.2.4`: L1 `tests/a2a/test_event_log.py::test_the_end_of_a_run_is_told_once_after_a_write_that_failed`, `tests/a2a/test_run_events_stored.py::test_a_change_beside_a_write_in_the_middle_loses_neither_event_nor_end`.
- `ARBORA-A2A-R001.2.5`: L1 `tests/a2a/test_run_events_stored.py::test_an_event_that_is_not_stored_ends_the_run_and_is_named`, `tests/a2a/test_run_events_stored.py::test_a_run_without_any_later_event_says_so_in_its_record`.
- `ARBORA-A2A-R043.10`: L2 `tests/a2a/test_agent_steps.py::test_an_interrupted_agent_is_told_with_the_calls_that_it_made`.
- `ARBORA-A2A-R043.11`: L4 `tests/scenarios/test_program_real_boot.py::test_a_person_and_an_agent_ask_about_a_large_text`; L1 `tests/mcp_server/test_agent_control.py::test_a_program_names_the_limit_that_ended_it`.
- `ARBORA-A2A-R043.12`: L4 `tests/scenarios/test_program_real_boot.py::test_the_engine_plans_the_parts_of_a_large_text` (planned).
- `ARBORA-A2A-R044`: L2 `tests/a2a/test_agent_rights.py::test_an_agent_without_the_right_does_not_start` (planned).
- `ARBORA-A2A-R045`: L2 `tests/a2a/test_choice_of_agents.py::test_a_question_gets_its_workflow_or_one_agent_or_the_assistant`.
- `ARBORA-A2A-R045.1`: L2 `tests/a2a/test_choice_of_agents.py::test_the_record_holds_the_way_the_scores_and_the_reason`.
- `ARBORA-A2A-R045.2`: L2 `tests/a2a/test_choice_of_agents.py::test_a_tie_is_never_settled_by_chance`.
- `ARBORA-A2A-R045.3`: L2 `tests/a2a/test_split_question.py::test_a_question_for_two_agents_gets_two_steps`; L4 `tests/scenarios/test_choice_real_boot.py::test_a_question_without_a_workflow_is_done_by_the_agents_of_its_parts`.
- `ARBORA-A2A-R045.4`: L2 `tests/a2a/test_choice_question.py::test_a_tie_asks_only_when_a_step_changes_something` (planned).
- `ARBORA-A2A-R045.5`: L2 `tests/a2a/test_shown_plan.py::test_the_plan_that_was_shown_starts_though_a_model_would_split_again`; L4 `tests/scenarios/test_choice_real_boot.py::test_a_question_without_a_workflow_is_done_by_the_agents_of_its_parts`.
- `ARBORA-A2A-R046`: L2 `tests/a2a/test_answer_sources.py::test_each_fact_names_a_call_that_came_back` (planned).
- `ARBORA-A2A-R046.1`: L2 `tests/a2a/test_missing_data.py::test_each_call_without_data_has_its_line_and_the_end_says_so` (planned).
- `ARBORA-A2A-R046.2`: L2 `tests/a2a/test_missing_data.py::test_a_run_stores_nothing_without_the_call_it_came_from` (planned).
- `ARBORA-A2A-R047`: L4 `tests/a2a/test_follow_up_graph.py::test_a_follow_up_runs_only_what_is_missing_or_old` (planned).
- `ARBORA-A2A-R048`: L4 `tests/scenarios/test_every_door.py::test_one_request_gives_the_same_graph_and_record_at_every_door` (planned).
- `ARBORA-A2A-R050`: planned `tests/agent_runs/test_private_addresses.py::test_an_address_made_after_a_private_read_waits` (L4).
- `ARBORA-A2A-R051`: planned `tests/agent_runs/test_declared_ways.py::test_each_listed_place_ends_with_its_fault_or_names_its_way` (L4).
- `ARBORA-A2A-R051.1`: `tests/agent_host/test_missing_parts.py::test_a_refusal_is_never_told_as_a_fault` (L2).
- `ARBORA-A2A-R001.8`: L3 `tests/a2a/test_answer_in_time.py::test_a_long_run_is_answered_with_its_id_and_goes_on`, `::test_a_caller_who_goes_away_does_not_end_the_run`, `::test_each_door_says_that_a_line_waits`.
- `ARBORA-A2A-R001.10`: L2 `tests/test_run_records.py::test_a_slow_engine_holds_up_nobody_while_it_keeps_a_record`; L2 `tests/a2a/test_run_own_session.py::test_an_end_whose_answer_was_lost_is_stored_once`.
- `ARBORA-A2A-R001.11`: L2 `tests/a2a/test_run_worker.py::test_a_hold_is_renewed_while_all_other_threads_wait`; L2 `tests/a2a/test_run_worker.py::test_a_renewal_that_never_answers_ends_no_run`.
  - Tests: `tests/a2a/test_run_stall.py::test_a_stalled_verdict_requests_one_stop_and_a_healthy_or_refused_answer_changes_nothing`, `tests/a2a/test_run_stall.py::test_each_active_run_is_asked_within_a_bounded_number_of_ticks`
  - Fixture: `stall_engine_double`, a recording decide client that answers `stalled` for run A, `healthy` for run B and refuses run C with STALL_CLOCK_REGRESSED, plus one run on hold; for the second test 201 active runs that all answer `healthy`.
  - Asserts: run A gets exactly one stop request with reason `stalled` and one `DecisionLog` record; run B and the held run get none; the request params equal the seven facts byte for byte; the refusal of run C is traced and the next tick asks again; with 201 runs the first tick asks the 200 lowest run ids and the second tick asks the one left out first.
  - Negative: an unreachable engine takes no action and the run continues; a second `stalled` verdict for a stopping run requests no second stop; a run whose snapshot lacks the start time is refused PARAMETER_INVALID, traced, and not stopped.
- `ARBORA-A2A-R002.2.3.2`: `tests/a2a/test_tool_task_served.py::test_no_consumer_starts_where_nobody_can_order_a_tool_task` (L1) and `tests/test_real_boot.py::test_a_tool_task_put_into_the_queue_directly_is_never_run` (L3, real engine) prove that nothing works through the queue without an admitter.
- `ARBORA-A2A-R002.2.5`: planned L3 on a real engine with the person, a second person and a disabled person.
