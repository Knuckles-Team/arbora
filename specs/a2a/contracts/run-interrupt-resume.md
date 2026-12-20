# Seam: interrupt with a payload, resume with a value

Provider: meristem MERISTEM-RUN-R024
Consumer: arbora ARBORA-A2A-R030
Provider: arbora ARBORA-A2A-R030
Consumer: overstory OVERSTORY-APPS-R058

An interrupt node ends the harness step with a durable payload and a `suspended` checkpoint, then lets the host release the run. The host resumes the run by presenting a value. Arbora owns the lease release, the approver check, the signed grant and the re-queue; the harness owns the schema check of the node and the use of the value as the node output.

## Wire shape

Harness to host, at the interrupt: `{interrupt_id, payload, schema_digest, approver_role, deadline_ms, checkpoint_revision}`. Arbora stores it as the WorkItem metadata key `interrupt`, then defers the item to `deadline_ms` so no consumer claims it earlier.

Host to harness, at the resume: `ResumeValue{interrupt_id, value, resumed_by}`. Arbora stores `{interrupt_id, value_digest, value_ref, resumed_by, resumed_at_ms}` under the metadata key `resume`, then defers the item to now. The reclaim consumer claims the item and `resume_reclaimed` passes the `ResumeValue` to the harness.

A2A: the task state `input-required` carries `{interrupt_id, payload, approver_role, deadline_ms}`. The `arbora.plan/confirm` resume message carries `{interrupt_id, value}` with the detached signature over its canonical bytes.

Served read `runs.suspended` (provider arbora `ARBORA-A2A-R030`, consumer the overstory inbox `OVERSTORY-APPS-R058`): request `{since?: string, limit?: number}` with `limit` at most 100, reply `{items: [{interrupt_id, run_id, payload, node, suspended_at_ms, may_resume}], resolved: [interrupt_id], cursor}`. `since` is the `cursor` of an earlier reply. `resolved` lists interrupts resumed, cancelled or timed out after `since`, so a client drops them without a reload. `may_resume` is true when the caller holds the interrupt's approver role. The list is tenant-scoped, and p95 <= 60 ms for a 1,000-item page at limit 100.

## Refusal codes

- `INTERRUPT_VALUE_INVALID`: the value fails the stored schema; the run stays suspended.
- `INTERRUPT_NOT_SUSPENDED`: no open interrupt with that id.
- `INTERRUPT_STALE`: the interrupt names a checkpoint revision older than the head.
- `INVALID_SIGNATURE`, `GRANT_REPLAYED` and `APPROVAL_CHAIN_UNQUALIFIED`: the existing signed-approval refusals of `arbora/a2a/confirm.py`.
- `ACCESS_DENIED`: the caller lacks the approver role or the run's tenant, or `runs.suspended` receives a cursor issued to another tenant.

## Authoritative types

- Provider: meristem `meristem/graph/dependency.py` (task kinds) and `meristem/host_ports.py`.
- Consumer: arbora `arbora/a2a/run_suspend.py` (`HostSuspender`, `SuspendedRuns`, new) and `arbora/api/ops/run_resume.py` (new).

## Test vectors

- Consumer: `tests/a2a/test_run_suspend_served.py::test_suspended_runs_hold_no_poll_and_resume_on_another_replica` (new) and `tests/a2a/test_run_suspend_bench.py::test_one_thousand_suspended_runs_hold_zero_polls_and_renewals` (new).
- Provider: the interrupt acceptance of `MERISTEM-RUN-R024` in the meristem repository.
