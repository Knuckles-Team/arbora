# ARBORA-MONITORING — Research

Governing spec: [spec.md](spec.md). Phase 0 unknowns, their resolutions, and the readiness record for rows `ARBORA-MONITORING-R001` to `ARBORA-MONITORING-R029`.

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
- Live finding of 2026-12-18: the earlier webhook relay called two retired tool names and no agent started; this is why `ARBORA-MONITORING-R001` is a hard cutover and `ARBORA-MONITORING-R003` and `ARBORA-MONITORING-R004` exist.

## Assumptions

- A-1 Status: resolved-by-fact `arbora/gateway/fleet_events.py:1` Decision: extend the existing door; no second receiver.
- A-2 Status: decided D-1 Decision: push is primary, pull is the safety net, and the heartbeat makes silence an event.
- A-3 Status: decided D-2 Decision: a restart of the engine store is never auto-approved, because a cold start takes about 20 minutes; the closed low-risk list holds four classes only.
- A-4 Status: resolved-by-fact `ARBORA-OPS-R069` Decision: the case machine and dedupe live in medulla; arbora drives them through served methods.

## Gap sweep

- crud: `ARBORA-MONITORING-R001` creates events, `ARBORA-MONITORING-R012` creates outcomes; both are create-only records.
- consumers: `ARBORA-MONITORING-R007` consumes events; `ARBORA-MONITORING-R017` and `ARBORA-MONITORING-R019` consume outcomes.
- config: `ARBORA-MONITORING-R001` token reference and `ARBORA-MONITORING-R013` schedule cadence; the page limits are constants in `ARBORA-MONITORING-R011`.
- docs: `ARBORA-MONITORING-R013` is named in the use-case page for the standing job; `quickstart.md` shows the loop.
- observability: `ARBORA-MONITORING-R015` exports the three signals; every transition is a trace event of the engine.
- security-privacy: `ARBORA-MONITORING-R001` token boundary and `ARBORA-MONITORING-R002` no raw retention; coverage data holds no host names (`ARBORA-MONITORING-R014`).
- performance: `ARBORA-MONITORING-R008` bounds queries; `ARBORA-MONITORING-R001` caps 256 alerts per request.
- deploy: `ARBORA-MONITORING-R001` hard cutover of the receiver; `ARBORA-MONITORING-R013` creates schedules at provisioning.
- non-goals: n/a: arbora does not write rules, does not own the case machine and does not hold repository credentials.

## Contradictions

- same-repo: none — `ARBORA-OPS-R069` says `fleet_events.py` stays observation only; `ARBORA-MONITORING-R002` adds fields and decides no state.
- cross-repo-index: C-1 the `AlertCase` rows in medulla are written by another lane; ids pending. Resolution: decided D-3, the seam is named in `contracts/medulla-alert-case.md` without child ids until medulla lands them.
- constitution: none — additive package; no admission decision narrows.
- ecosystem-boundaries: none — facts and case records stay in medulla, queries in the connector, harness in-run work in meristem.
- builtin counts: C-2 `ARBORA-BUILTIN-R001` states five tier-1 agents; `ARBORA-BUILTIN-R082` adds a sixth. Resolution: decided D-4, row R001 is corrected in place to say the tier-1 count is six and the total is 18.

## Alternatives

- Poll only. Rejected: a 5 minute floor on latency for a storage fault.
- Webhook only. Rejected: it failed silently when the relay called retired tools.
- Auto-restart the engine store. Rejected: a 20 minute cold start under load can exceed the startup budget.
- Keep the case machine in arbora. Rejected: `ARBORA-OPS-R069` and the engine own incident state.
- A second receiver beside the first. Rejected: hard cutover, no legacy support.

## Review

- Author: the arbora lane of the native monitoring program
- Reviewer: pending an independent `spec-red-team` pass by the orchestrator
- R-1: the Depends clause of `ARBORA-MONITORING-R009` names `ARBORA-OPS-R901` because the governed-action rows are parked. Closed by: `ARBORA-MONITORING-R009`.
