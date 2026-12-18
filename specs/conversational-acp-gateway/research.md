# ARBORA-ACP — Research

Governing plan: [plan.md](plan.md). Phase 0 lists no open unknowns. This file holds the readiness record.

## Grounding

- Entry point (HTTP): `arbora/gateway/graph_api.py:253` calls `register_acp_routes` (`arbora/acp/http_transport.py:470`).
- Entry point (stdio): `arbora/acp/local_runtime.py:122` (`main`) composes the host and calls `serve` (`arbora/acp/stdio_transport.py:38`).
- Entry point (central): `arbora/mcp_server/hosted_invocation.py:86` (`configure_acp`) calls `configure_central_acp` (`arbora/acp/central_runtime.py:277`).
- Session policy: `arbora/acp/session_policy.py:96` (`AcpSessionAdmission`) and the refusal enum at `arbora/acp/session_policy.py:21`.
- Coding admission: `arbora/acp/coding_session.py:82` (`CodingSessionAdmission`), with `decide_effect` at `arbora/acp/coding_session.py:136`.
- Config: `arbora/acp/coding_session.py:181` reads `ACP_TRUSTED_ROOTS`; the default is empty.
- Protocol projection: `arbora/acp/adapter.py:97` (`HostedACPAgent`), `arbora/acp/adapter.py:420` (`_ReadTransport`), `arbora/acp/adapter.py:485` (`_EffectTransport`) and `arbora/acp/adapter.py:591` (`_ClientTransport`).
- Refusal mapping: `arbora/acp/adapter.py:81` (`_refusal_error`) maps a reason to ACP error -32001.
- Trace: `arbora/acp/trace.py:30` (`emit_acp_record`) writes to the logger `arbora.observability.acp`.
- Carrier refusals: `arbora/acp/http_transport.py:35` (`_CarrierRefusal`) holds the lowercase wire reasons of the HTTP carrier.
- Store: none. Sessions, grants and connections live in memory; `arbora/acp/local_history.py:27` keeps the local history record for the stdio profile.
- Existing rows: `ARBORA-ACP-R001.1` to `ARBORA-ACP-R001.9.3`; `ARBORA-OPS-R843.1` names `ARBORA-ACP-R001.1` as the ACP admission owner.
- Cross-repo rows: `MERISTEM-RUN-R001.11` provides `iterate_client_run`, which the adapter calls with its client transport. `TUIG-RUNTIME-R011.14` consumes the local stdio backend. `ARBORA-ACP-R001.2` is retired to `MERISTEM-RUN-R001`.

## Assumptions

- A-1: The identity path is the only credential authority. Status: resolved-by-fact `arbora/acp/http_transport.py:233`. Decision: `_authority` resolves the verified session and refuses query or replay identity.
- A-2: The chat adapter may be absent. Status: resolved-by-fact `arbora/acp/adapter.py:197`. Decision: admission passes `chat_adapter_available` from the host composition and refuses when it is false.
- A-3: Refusal reasons need one upper-snake name each. Status: decided D-1. Decision: the Refuses clause names enum members that carry an underscore.
- A-4: Reads need no trace record. Status: decided D-2. Decision: the trace covers admissions and effect decisions only.
- A-5: Effects forward after permission, not as previews. Status: decided D-3. Decision: `ARBORA-ACP-R001.5` governs effects on every profile.

## Gap sweep

- crud: ARBORA-ACP-R001.1
- consumers: ARBORA-ACP-R001.9.1
- config: ARBORA-ACP-R001.4
- docs: n/a: quickstart.md documents the routes and no row adds a document
- observability: ARBORA-ACP-R001.7
- security-privacy: ARBORA-ACP-R001.9.2
- performance: ARBORA-ACP-R001.9.2
- deploy: ARBORA-ACP-R001.9.3
- non-goals: n/a: durable replay, session load and standard streamable HTTP stay out of scope

## Contradictions

- same-repo: C-1, C-2, C-3
- cross-repo-index: none found; `MERISTEM-RUN-R001.11` provides the run loop and `TUIG-RUNTIME-R011.14` consumes the stdio backend
- constitution: none found; the projection adds no second agent loop or store
- ecosystem-boundaries: none found; arbora owns the door and meristem owns the run loop
- C-1: `ARBORA-ACP-R001.6` said every reason returns as ACP error -32001, but the effect path raises `ClientCapabilityRefused` (`arbora/acp/adapter.py:567`). Resolution: resolved ARBORA-ACP-R001.6.
- C-2: The title of `ARBORA-ACP-R001.7` says one record per capability request, but `_ReadTransport.call` emits none. Resolution: decided D-2.
- C-3: `ARBORA-ACP-R001.9` and `ARBORA-ACP-R001.9.1` said effects stay previews, but `_ClientTransport` forwards them after permission (`arbora/acp/adapter.py:598`). Resolution: decided D-3.

## Decisions

- D-1: `UNAUTHENTICATED` has no underscore, so no Refuses clause names it. Carrier reasons such as `duplicate_request` stay in the row prose.
- D-2: A read needs no permission, so it carries no trace record. The caller chain of `ARBORA-ACP-R001.7` names admission and the effect path only.
- D-3: Effects follow the permission path of `ARBORA-ACP-R001.5`. The rows `ARBORA-ACP-R001.9` and `ARBORA-ACP-R001.9.1` now say so.

## Alternatives

- A REST fallback when the chat adapter is absent. Rejected: `ARBORA-ACP-R001` forbids a local reply or fallback.
- A durable grant store. Rejected: grants end with the session, so no store is needed.
- A second agent loop for the central profile. Rejected: `ARBORA-ACP-R001.9.3` reuses the `agents.run` operation.

## Review

- Author: spec-readiness author agent ARB-B
- Reviewer: spec-readiness reviewer agent ARB-B-REV
- R-1: R001.1 said no transport is wired yet, but new_session calls admit today (adapter.py:197). Closed by: ARBORA-ACP-R001.1 | decided D-3
- R-2: R001.4 and R001.5 Refuses omitted CHAT_ADAPTER_UNAVAILABLE, IDLE_EXPIRED and ABSOLUTE_EXPIRED, which decide_effect raises through check_message (coding_session.py:147). Closed by: ARBORA-ACP-R001.4 | decided D-1
- R-3: R001.1 omitted check_bound_message (session_policy.py:143), the only source of PRINCIPAL_MISMATCH. Closed by: ARBORA-ACP-R001.1 | decided D-1
- R-4: R001.7 and R001.5 called emit_acp_record and _EffectTransport new, and R001.4 to R001.8 and test-spec marked built tests planned. Closed by: ARBORA-ACP-R001.7 | decided D-2
- R-5: Checked R001.3 to R001.9.3 cites and the failure matrix against adapter, coding_session, trace, http_transport and central_runtime. The effect path derives chat_adapter_available from the factory alone (adapter.py:530), while new_session also accepts a hosted turn (adapter.py:213). Left for the owner. Closed by: ARBORA-ACP-R001.5 | decided D-3
