# Schedules that run agents and source syncs

Seam between `ARBORA` and the engine. The engine owns the schedule, its timer, the delegation and the task queue. Arbora owns the run. This file holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-DURABLE-KERNEL-R887.1
Provider: medulla MEDULLA-DURABLE-KERNEL-R887.2
Provider: medulla MEDULLA-DURABLE-KERNEL-R914
Provider: medulla MEDULLA-IDENTITY-R744.1
Provider: medulla MEDULLA-PLACEMENT-R002.601
Provider: medulla MEDULLA-PLACEMENT-R751.756
Provider: medulla MEDULLA-PLACEMENT-R751.759
Provider: medulla MEDULLA-PLACEMENT-R751.763
Provider: medulla MEDULLA-PLACEMENT-R751.765
Consumer: arbora ARBORA-OPS-R020.6.9
Consumer: arbora ARBORA-OPS-R022.2.8
Consumer: arbora ARBORA-OPS-R022.2.10
Consumer: arbora ARBORA-OPS-R022.2.16
Consumer: arbora ARBORA-OPS-R022.2.17
Consumer: arbora ARBORA-OPS-R022.2.18
Consumer: arbora ARBORA-OPS-R022.2.20
Consumer: arbora ARBORA-OPS-R022.2.21

## Wire shape

- A claimed `agent_run` task holds the agent, the task text and the delegation. A claimed `source_sync` task holds the source, the mode, the graph and the person.
- The answers of the schedule reads hold the end and the state of the delegation: `active`, `expiring` or `invalid`.
- `SchedulePause` and `ScheduleResume` name the schedule and its graph. A repeated call changes nothing. Each window that comes due during a pause is recorded as `skipped` with the reason `paused`, and a resume does not run it later.

## Refusal codes

- `DELEGATION_INVALID`: the delegation ended, was withdrawn or does not belong to the run.
- `SCHEDULE_NOT_FOUND`: the caller owns no schedule of that name.

## Authoritative types

The schedule record, the delegation record and the task of the engine contract.

## Test vectors

- `tests/api/test_scheduled_agent_run_served.py` (planned) and `tests/ingest/test_scheduled_source_sync_served.py` (planned).
- `tests/api/test_schedule_ops.py` and `tests/api/test_schedule_served.py` for pause, resume and the outcomes.
