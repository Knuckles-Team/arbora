# ARBORA-MONITORING — Data model

Governing spec: [spec.md](spec.md).

## Entities

- `FleetEvent` (existing): source, severity, subject, status, summary, received_at. New fields: `fingerprint`, `playbook`, `affected`, `cause_hint`, `domain`.
- `AlertOutcome`: written by the engine only (`MEDULLA-DECISION-ENGINE-R911.4`). Arbora reads it and holds no model or writer.
- `Finding`: case id, query text, window, result digest, summary.
- `CoverageEntry`: playbook id, domain, default level, evidence query names. It holds no auto-approve policy, effect class or data-bearing flag.
- `InventoryTarget` (read only): inventory id, `data_bearing`, target class (`engine_store`, `engine`, `monitoring_stack`, `workload`), declared scratch paths with the minimum age, and the rerun allowlist of jobs.

The `AlertCase` machine (the states and events of `MEDULLA-DECISION-ENGINE-R911.1`, including `reopen`, `timeout` and `age_out`) is owned by medulla and described in [contracts/medulla-alert-case.md](contracts/medulla-alert-case.md). Arbora never sets a case state.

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

Initial: Armed, only when no Watchdog event is stored. At start the machine reads the last stored Watchdog event and resumes `Late` or `Blind` from it.
Terminal: none.
Refusal: HEARTBEAT_TRANSITION_REFUSED (an event name other than `beat` or `miss`).
Illegal pairs: none among the 4 states and 2 events; every pair is an edge, and any other event name is refused.
