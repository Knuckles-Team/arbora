# ARBORA-MONITORING — Research

Governing spec: [spec.md](spec.md). Phase 0 unknowns, their resolutions, and the readiness record for rows `ARBORA-MONITORING-R001` to `ARBORA-MONITORING-R042`.

## Grounding

- `arbora/gateway/fleet_events.py:1` — the fleet events door, `FleetEvent`, `normalize_payload`, `_alertmanager_event` (`ARBORA-MONITORING-R001`, `ARBORA-MONITORING-R002`).
- `arbora/messaging/alert_intake.py:1` — text delivery of an alert on the default channel (`ARBORA-MONITORING-R005`).
- `ARBORA-OPS-R069` — arbora decides no incident state; the engine methods `IncidentRecordAnomaly`, `IncidentCorrelate` and `IncidentSetStatus` stay with medulla (`ARBORA-MONITORING-R006`).
- `ARBORA-A2A-R013` — push notifications from a durable engine queue (`ARBORA-MONITORING-R005`).
- `ARBORA-OPS-R022.2.6` and `ARBORA-OPS-R022.2.9` — `schedules.create` and `schedules.runs` (`ARBORA-MONITORING-R003`, `ARBORA-MONITORING-R013`).
- `ARBORA-OPS-R901` — the plan lease, the closest existing machine to a governed action (`ARBORA-MONITORING-R009`).
- `ARBORA-BUILTIN-R001` to `ARBORA-BUILTIN-R005` — the built-in agent catalog this loop extends (`ARBORA-MONITORING-R007`, `ARBORA-MONITORING-R014`).
- `MEDULLA-DECISION-ENGINE-R704` — playbook triage, evaluate-only; heal execution is the known gap (`ARBORA-MONITORING-R006`, `ARBORA-MONITORING-R009`).
- `ARBORA-HOST-R033` — create-if-absent records (`ARBORA-MONITORING-R001`, `ARBORA-MONITORING-R012`).
- Live finding of an earlier outage: the webhook relay called two retired tool names and no agent started; this is why `ARBORA-MONITORING-R001` is a hard cutover and `ARBORA-MONITORING-R003`, `ARBORA-MONITORING-R004` and `ARBORA-MONITORING-R030` exist.
- `PIPE-ALERT-RULES-R003.1` and `R003.6` — which severities escalate, and the dead-man notice (`ARBORA-MONITORING-R005`, `ARBORA-MONITORING-R011`, `ARBORA-MONITORING-R041`).
- Owner ruling 12-18: the owner hears alerts through arbora's own messaging, never straight from the alert manager, and an agent filters first. This replaces the earlier ruling for a direct alert manager page route and a hard cutover to it. Rows `ARBORA-MONITORING-R037` to `R042` follow it. The one direct message is the dead-man notice, a component outside arbora that says the triage path is down; it keeps the owner reachable when the filter itself fails, with fewer parts than a second alert receiver.
- `MEDULLA-DECISION-ENGINE-R911.1` to `R911.5` and `R704.12` to `R704.16` — the case machine, the outcome record and the heal declaration (`ARBORA-MONITORING-R006`, `ARBORA-MONITORING-R010`, `ARBORA-MONITORING-R012`).
- `CONN-LGTM-MCP-TELEMETRY-R008`, `R014`, `R015`, `R018` — the silence guard and the verify method (`ARBORA-MONITORING-R026`, `ARBORA-MONITORING-R033`).
- `CONN-CONTAINER-MANAGER-MCP-R030` to `R035` — the restart, status, undo and rerun tools (`ARBORA-MONITORING-R021`, `ARBORA-MONITORING-R023`).

## Assumptions

- A-1 Status: resolved-by-fact `arbora/gateway/fleet_events.py:1` Decision: extend the existing door; no second receiver.
- A-2 Status: decided D-1 Decision: push is primary, pull is the safety net, and the heartbeat makes silence an event.
- A-3 Status: decided D-2 Decision: a restart of the engine store is never auto-approved, because a cold start is long under load. The inventory marks the target class `engine_store`, and it never auto-approves. The closed low-risk list holds four classes only.
- A-4 Status: resolved-by-fact `ARBORA-OPS-R069` Decision: the case machine and dedupe live in medulla; arbora drives them through served methods.

## Gap sweep

- crud: `ARBORA-MONITORING-R001` creates events, `ARBORA-MONITORING-R012` creates outcomes; both are create-only records.
- consumers: `ARBORA-MONITORING-R007` consumes events; `ARBORA-MONITORING-R017` and `ARBORA-MONITORING-R019` consume outcomes.
- config: `ARBORA-MONITORING-R001` token reference and `ARBORA-MONITORING-R013` schedule cadence; the page limits are engine knobs read by `ARBORA-MONITORING-R011`.
- docs: `ARBORA-MONITORING-R013` is named in the use-case page for the standing job; `quickstart.md` shows the loop.
- observability: `ARBORA-MONITORING-R015` exports the three signals; every transition is a trace event of the engine.
- security-privacy: `ARBORA-MONITORING-R001` token boundary and `ARBORA-MONITORING-R002` no raw retention; coverage data holds no host names (`ARBORA-MONITORING-R014`).
- performance: `ARBORA-MONITORING-R008` bounds queries; `ARBORA-MONITORING-R001` caps 256 alerts per request.
- deploy: `ARBORA-MONITORING-R001` hard cutover of the receiver; `ARBORA-MONITORING-R013` creates schedules at provisioning.
- non-goals: n/a: arbora does not write rules, does not own the case machine and does not hold repository credentials.

## Contradictions

- same-repo: none — `ARBORA-OPS-R069` says `fleet_events.py` stays observation only; `ARBORA-MONITORING-R002` adds fields and decides no state.
- cross-repo-index: C-1 the `AlertCase` rows in medulla landed on their branch as `MEDULLA-DECISION-ENGINE-R911.1` to `R911.5`. Resolution: decided D-3, the seam names them in `contracts/medulla-alert-case.md`.
- governed door: C-3 the rows `MEDULLA-ORCH-VOCAB-R821` and `ARBORA-OPS-R997` are parked on the governed actions branch. Resolution: decided D-5, a `Cross-repo:` sentence and the refusal `GOVERNED_DOOR_UNAVAILABLE` (`ARBORA-MONITORING-R034`).
- page timing: C-4 the level 2 page at 60 minutes met the cap of one page per 60 minutes. Resolution: decided D-6, the page window is half open and runs per path (`ARBORA-MONITORING-R011`); the engine counts it per path.
- constitution: none — additive package; no admission decision narrows.
- ecosystem-boundaries: none — facts and case records stay in medulla, queries in the connector, harness in-run work in meristem.
- builtin counts: C-2 `ARBORA-BUILTIN-R001` states five tier-1 agents; `ARBORA-BUILTIN-R082` adds a sixth. Resolution: decided D-4, row R001 is corrected in place to say the tier-1 count is six and the total is 18.

## Alternatives

- Poll only. Rejected: a 5 minute floor on latency for a storage fault.
- Webhook only. Rejected: it failed silently when the relay called retired tools.
- Page through an alert manager receiver that bypasses the agent. Rejected by the owner: no raw alert reaches the chat; one dead-man notice covers a down triage path (`ARBORA-MONITORING-R041`), and the triage deadline covers a slow agent (`ARBORA-MONITORING-R038`).
- Forward every alert text and fall back to a direct send. Rejected: that is raw alert traffic with no filter.
- Auto-restart the engine store. Rejected: a cold start under load can exceed the startup budget.
- Keep the case machine in arbora. Rejected: `ARBORA-OPS-R069` and the engine own incident state.
- A second receiver beside the first. Rejected: hard cutover, no legacy support.

## Review

- Author: the arbora lane of the native monitoring program
- Reviewer: independent spec red-team, 2026-12-18 (approved conditional on the landing order below)
- Landing order after the 3.3.6 cut: medulla first, then scion-sdk (after release/0.18.0), then the connectors and pipelines, then arbora. The gate resolves medulla rows from the medulla main branch, so the rows `MEDULLA-DECISION-ENGINE-R704.13` and `MEDULLA-DECISION-ENGINE-R704.16` cited by `ARBORA-MONITORING-R027` become active rows only after medulla lands.
- R-1: the Depends clause of `ARBORA-MONITORING-R009` names `ARBORA-OPS-R901` because the governed-action rows are parked. Closed by: `ARBORA-MONITORING-R034`.
- R-2: the red-team review found 10 blockers and the fixes are the rows `ARBORA-MONITORING-R030` to `R036` and the edits of `R001` to `R029`. Closed by: `ARBORA-MONITORING-R030`.
- R-3: the second review found that the notice paths depend on the engine (AR-N1) and that the case verifier port had no provider (AR-N2). Closed by: `ARBORA-MONITORING-R005`, `ARBORA-MONITORING-R030` and `ARBORA-MONITORING-R033`.
