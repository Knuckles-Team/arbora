# ARBORA-MONITORING — Data model

Governing spec: [spec.md](spec.md).

## Entities

- `FleetEvent` (existing): source, severity, subject, status, summary, received_at. New fields: `fingerprint`, `playbook`, `affected`, `cause_hint`, `domain`.
- `AlertOutcome`: case id, playbook id, playbook revision, time to detect, time to triage, time to resolve, action taken, verified flag, false positive flag.
- `Finding`: case id, query text, window, result digest, summary.
- `CoverageEntry`: playbook id, domain, default level, `auto_approve`, evidence query names.

The `AlertCase` machine (11 states, 19 events) is owned by medulla and described in [contracts/medulla-alert-case.md](contracts/medulla-alert-case.md). Arbora never sets a case state.

## State machine: MonitoringHeartbeat

| From | Event | To |
|---|---|---|
| Armed | beat | Healthy |
| Armed | miss | Late |
| Healthy | beat | Healthy |
| Healthy | miss | Late |
| Late | beat | Healthy |
| Late | miss | Blind |
| Blind | beat | Healthy |
| Blind | miss | Blind |

Initial: Armed.
Terminal: none.
Refusal: HEARTBEAT_TRANSITION_REFUSED (an event name other than `beat` or `miss`).
Illegal pairs: none among the 4 states and 2 events; every pair is an edge, and any other event name is refused.
