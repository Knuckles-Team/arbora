# ARBORA-MONITORING — Implementation plan

Governing spec: [spec.md](spec.md). Rows: [requirements.md](requirements.md).

## Summary

This design names one interface per seam and one package. The loop reuses four live owners. The fleet events door (`arbora/gateway/fleet_events.py`) ingests and stores events. The engine owns the case machine, dedupe and incident state (`ARBORA-OPS-R069`). Arbora's messaging sends the owner only agent escalations and their follow-ups; one dead-man notice outside arbora covers a down triage path. The host scheduler runs three standing jobs. New code is one package, `arbora/monitoring/`, plus two edits (`fleet_events.py`, `gateway_metrics.py`).

Ingest decision: push is primary because it is fast, and pull is the safety net because push failed silently before. Both write one event per fingerprint, so a replay is harmless. The heartbeat turns silence into an event.

## Technical Context

- **Language/Version**: Python 3.14.
- **Primary Dependencies**: this package, `medulla` engine client, `scion-sdk` connector calls.
- **Storage**: engine records only (`FleetEvent`, `AlertOutcome`); arbora keeps the heartbeat machine in memory, which restarts `Armed`.
- **Testing**: pytest with spec markers; unit tests for pure functions, served tests for the registry scan and the receiver.
- **Target Platform**: POSIX/Linux deployable composition, one host process.
- **Project Type**: library and service (served operations, standing jobs and package data).
- **Performance Goals**: a stored event reaches a case in under 5 seconds; a storage fault reaches a page in under 5 minutes.
- **Constraints**: no incident state in arbora; no write outside a governed action; no host name in public files.
- **Scale/Scope**: 256 alerts per request, 20 queries per case, and the engine knob `alert.tenant_pages_per_hour` for pages.

## Constitution Check

- Spec standard (org): pass — one owning spec, extension rows in `ARBORA-BUILTIN`.
- Ecosystem boundaries (org): pass — medulla owns the case machine and records, the lgtm connector owns queries, arbora owns the door and the standing jobs.
- R-I one door, no policy table: pass — every write is a governed action.
- R-II every module reachable from a production caller: pass — see the caller chain below.
- R-III public specs complete: pass — no private path or host name.

## Project Structure

```
specs/monitoring/                  (new)
arbora/monitoring/                 (new: intake, reconcile, heartbeat, cases, dispatch, evidence, redact, remediation, heal, verify, escalation, outcome, coverage, hostcheck, targets, schedules, review, signals)
arbora/gateway/fleet_events.py     (edit: new fields and lifecycle sources)
arbora/observability/gateway_metrics.py (edit: three series)
tests/monitoring/                  (new)
```

## Phase 0: Research

Unknowns and their resolutions are in [research.md](research.md): the ingest mode, the auto-approve list and the case machine owner.

## Phase 1: Design

- **Owner:** arbora owns ingest, dispatch, evidence, governed remediation wiring, notification and standing jobs. Medulla owns the case machine and records.
- **Cohesion:** one package `arbora/monitoring` holds the loop; the door edit stays in `fleet_events.py`.
- **Dependency direction:** `arbora/monitoring` imports the fleet call helper and the record helper; nothing imports it except the host composition and the task worker.
- **Interface depth:** each module holds one public function; the seams are the two contracts.
- **Coverage:** the table is data in `arbora/monitoring/coverage.json` (`ARBORA-MONITORING-R014`). The rules live in the alert rules repository and name a playbook id; the table holds no policy. The first set covers runtime, hosts, development and release, and evolution.
- **State:** the heartbeat machine only; everything else is engine state.
- **Special cases:** an engine without the triage-case methods refuses `UNAVAILABLE` and the pull job keeps the events; a connector that is not served raises a degraded event.
- **Environment:** the receiver token resolves through `FLEET_EVENTS_TOKEN_REF`; the schedules need `schedules.create` served.

## Phase 2: Task approach

`tasks.md` orders rows producer first: the door fields, then the reconcile job, the heartbeat, admission, dispatch, evidence, remediation and heal classes, verify, escalation, outcome and the schedules.

## Complexity Tracking

None. The check passed.

## Build contract

- `pre-commit run --files $(git diff --name-only origin/main...HEAD)` covers formatting, coupling, secrets and complexity.
- `pre-commit run spec --hook-stage manual --all-files` enforces the spec standard.
- `python3 scripts/check_public_specs.py` keeps the public spec self-contained.
- `uv run pytest tests/monitoring tests/gateway -q` is the focused proof.

## Production caller chain

Ingest: the alert manager posts to the fleet events route, then `normalize_payload`, then `create_record`, then the engine task queue, then `arbora/monitoring/cases.py::admit`, then `dispatch.py`, then `agents.run` with the agent `alert-triage`. Standing jobs: the engine schedule tick, then the work item, then `reconcile.py::reconcile`.

## Cross-repo seams

- `ARBORA-MONITORING-R006` and `MEDULLA-DECISION-ENGINE-R704`: [contracts/medulla-alert-case.md](contracts/medulla-alert-case.md).
- `ARBORA-MONITORING-R008` and the lgtm connector: [contracts/lgtm-telemetry.md](contracts/lgtm-telemetry.md).
