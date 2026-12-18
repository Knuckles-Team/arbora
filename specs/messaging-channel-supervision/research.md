# ARBORA-MESSAGING — Research

## Grounding

- Entry point: `arbora/mcp_server/composition.py:1052` calls `start_messaging_intake` when the composition plan admits intake.
- Intake rule: `arbora/mcp_server/composition.py:232` (`detect_composition`) ANDs the explicit flag with the host role or the served network host.
- Intake boundary: `arbora/messaging/intake.py:58` (`start_messaging_intake`) and `arbora/messaging/intake.py:28` (`run_owned_intake`).
- Lease authority: `arbora/messaging/lease.py:243` (`acquire_intake_lease`), `arbora/messaging/lease.py:490` (`run_with_intake_leases`) and `arbora/messaging/lease.py:569` (`run_owned_intake`).
- Lease machine: `arbora/messaging/lease.py:183` (`transition`) is the one writer of `IntakeLease.state`.
- Poll loop: `arbora/messaging/polling.py:91` (`run_poll_loop`) and `arbora/messaging/polling.py:45` (`_serve`).
- Router: `arbora/messaging/router.py:135` (`_start_one_backend`), `arbora/messaging/router.py:244` (`stop`) and `arbora/messaging/router.py:281` (`_supervise_backend`).
- Supervision table: `arbora/messaging/supervision.py:73` (`_TRANSITIONS`) and `arbora/messaging/supervision.py:116` (`transition`).
- Registry: `arbora/messaging/registry.py:177` (`create_backend`) and `arbora/messaging/registry.py:286` (`create_all_enabled`).
- Health: `arbora/messaging/health.py:32` (`messaging_intake_component`) and `arbora/observability/runtime_health.py:289` (`connector_components_probe`).
- Sender admission: `arbora/messaging/planner_handler.py:38` (`sender_admitted`) and `arbora/messaging/sender_identity.py:87` (`session_for_sender`).
- Inbound ingress: `arbora/messaging/webhook_ingress.py:58` (`handle_inbound`), registered at `arbora/gateway/graph_api.py:257`.
- Adapter base: `arbora/messaging/backends/_channel_http.py:68` (`HttpChannelBackend`) owns the webhook, stream and poll inbound shapes.
- Commands: `arbora/messaging/commands.py:87` (`handle_command`) and `arbora/messaging/commands.py:58` (`command_specs`).
- Memory webhooks: `arbora/api/ops/messaging.py:347` (`operations`), `arbora/messaging/webhook_delivery.py:86` (`deliver_with_retry`) and `arbora/messaging/memory_webhooks.py:165` (`run_pump`).
- Pump start: `arbora/mcp_server/composition.py:1057` calls `start_memory_webhook_pump`.
- Data store: the engine KV namespaces `webhook_subscriptions` and `webhook_dead_letters`, written at `arbora/messaging/memory_subscriptions.py:109` and `arbora/messaging/memory_webhooks.py:149`.
- Inbox dedupe: `arbora/messaging/inbox.py:28` (`_inbox_id`) derives the row id from the platform message id.
- Cross-repo rows: `SCION-CONNECTOR-CONTROL-R065.3`, `MEDULLA-DURABLE-KERNEL-R750.750`, `MEDULLA-DECISION-ENGINE-R073.7`, `MEDULLA-ORCH-VOCAB-R811` and `MEDULLA-UNIFIED-DATA-PLANE-R700`.
- Existing rows: `ARBORA-IDENTITY-R004.3`, `ARBORA-INGRESS-R001`, `ARBORA-OPS-R897.1` and `ARBORA-OPS-R897.4`.

## Assumptions

- A-1: Every additional channel adapter shares one HTTP base class. Status: resolved-by-fact `arbora/messaging/backends/_channel_http.py:68`. Decision: the adapter rows share one clause shape per inbound mode.
- A-2: A typed exception without a wire code is not a refusal code. Status: decided D-1. Decision: rows that raise only such an exception write `Refuses: none.` and name the exception in the Outcome.
- A-3: The inbound route and the health read must use the same intake switch as composition. Status: decided D-2. Decision: the rows keep the composition rule, and the narrower code check is recorded as C-2.
- A-4: The intake lease state is not persisted by Arbora. Status: resolved-by-fact `arbora/messaging/lease.py:168`. Decision: the engine WorkItem row stays the durable owner record.

## Gap sweep

- crud: ARBORA-MESSAGING-R700.1
- consumers: ARBORA-MESSAGING-R005.1.1
- config: ARBORA-MESSAGING-R003
- docs: n/a: the rows and the quickstart describe the switches, and no separate guide is added
- observability: ARBORA-MESSAGING-R700.4
- security-privacy: ARBORA-MESSAGING-R007.1
- performance: ARBORA-MESSAGING-R800.6
- deploy: ARBORA-MESSAGING-R800.3
- non-goals: ARBORA-MESSAGING-R006

## Contradictions

- same-repo: C-1, C-2 and C-4
- cross-repo-index: C-3; every other cited row resolves in the index
- constitution: none found; the sender allowlist is configuration, not a policy table under the one-door article
- ecosystem-boundaries: C-5
- C-1: `ARBORA-MESSAGING-R003` said the supervisor moves a backend to `BACKING_OFF`, but `_supervise_backend` (`arbora/messaging/router.py:281`) never calls `transition`. Resolution: resolved ARBORA-MESSAGING-R003; the row now states that the recorded state stays `RUNNING`.
- C-2: `intake_enabled` (`arbora/messaging/webhook_ingress.py:37`) requires the host role, but composition also admits the served network host. Resolution: decided D-2.
- C-3: `ARBORA-MESSAGING-R006` linked `MERISTEM-INTEGRATION-R002` and `MERISTEM-INTEGRATION-R019`, which the index does not hold. Resolution: resolved ARBORA-MESSAGING-R006; the row no longer cites them.
- C-4: the docstring of `arbora/messaging/supervision.py:13` says meristem owns the adapter contract, but `ARBORA-MESSAGING-R006` gives it to Arbora. Resolution: resolved ARBORA-MESSAGING-R006; the row is the authority and the docstring is stale.
- C-5: connectors own the calls of one external system, but Arbora's channel adapters call chat platforms. Resolution: decided D-3.

## Decisions

- D-1: A row whose refusal is a typed exception with no code writes `Refuses: none.` No code is invented.
- D-2: The rows keep the composition rule: the explicit flag, and either the host role or the served network host. `intake_enabled` must accept the served network host too, so this gap goes to delivery.
- D-3: Channel adapters stay in Arbora, because channel intake is admission at the one door. A move to connectors is a separately routed feature.
- D-4: `BACKING_OFF` stays a legal table state that no caller writes today.

## Alternatives

- One connector repository per chat platform. Rejected: intake admission, the sender allowlist and the lease belong to the door.
- A wire refusal code per supervision exception. Rejected: the exceptions never cross a served boundary, so no reader needs a code.
- A host lock for the poller singleton. Rejected: the engine WorkItem lease already admits one poller per channel identity.

## Review

- Author: spec-readiness author agent ARB-A
- Reviewer: spec-readiness reviewer agent ARB-B
- R-1: Rows R001.1 to R800.1003 called built code new or planned: `session_for_sender`, `webhook_ingress.py`, 21 adapter modules, `SubscriptionStore`, `sign_payload`, the import-boundary test and the benchmark. All exist. Closed by: ARBORA-MESSAGING-R008.1
- R-2: `ARBORA-MESSAGING-R007.1` said the sender map is read with `setting()` from `config.json`. Code reads `MESSAGING_SENDER_PRINCIPALS` with `read_env`. Closed by: ARBORA-MESSAGING-R007.1
- R-3: `ARBORA-MESSAGING-R005.1` and `ARBORA-MESSAGING-R008.1` stated the composition intake rule as built. Both the health read and the inbound route accept only the host role today. Closed by: decided D-2
- R-4: Assumption A-3 said the route and health use the composition switch, which C-2 contradicts. Closed by: decided D-2
- R-5: `ARBORA-MESSAGING-R004` said every supervised backend moves to STOPPING, but a STOPPED backend has no such edge. Closed by: ARBORA-MESSAGING-R004
- R-6: Sampled 14 of 54 rows (R002, R003, R004, R005.1, R005.1.1, R006, R007, R007.1, R008.1, R009.1, R700.1, R800.1, R800.1003, R800.6) plus every refusal code by grep. All codes exist, router, supervision and lease anchors hold, and `_supervise_backend` calls no `transition`. Closed by: ARBORA-MESSAGING-R003
