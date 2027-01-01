# ARBORA-OPS data model

## OpSpec

Frozen pydantic model in `arbora/api/registry/spec.py`. It is one operation's stable wire identity and authority requirements.

| Field | Type | Meaning |
|---|---|---|
| `id` | `str` | Stable dotted operation name. |
| `verb` | `Verb` | The intent tool that serves it: find, ask, why, write, act or manage. |
| `binding` | `EgMethod` or `Composite` | Engine method or dotted Arbora service handler. |
| `scopes`, `executor_scopes` | `frozenset[str]` | Caller scopes, and the scopes of a service-executed call. |
| `effect`, `principals`, `audit`, `idempotency` | enums | Authority, principal rule, audit class and idempotency mode. |
| `surfaces`, `http` | `frozenset[Surface]`, `HttpShape` | Served transports and the REST method and path. |

`Registry` in `arbora/api/registry/registry.py` holds the specs, produces the canonical form and the SHA-256 registry digest.

## IngestSourceRecord

Frozen pydantic model in `arbora/ingest/service.py`. It is one ingestion source's identity and current state.

| Field | Meaning |
|---|---|
| `source_id`, `tenant`, `state` | Source identity (`<server>/<source>` for connector sources), owning tenant and state. |
| `connector`, `record_type`, `incremental`, `cursor`, `records`, `last_job_id` | Connector source declaration and progress. |
| `sync_state`, `sync_reason`, `sync_engine_code` | Outcome of the last sync. |
| `connector_state` | State of arbora's connection to the connector, as in `fleet.status`; empty without one. |

`ConnectorIngestRunner` in `arbora/ingest/connector_sources.py` produces these records for connector sources.

Planned: `PlanState`, `PlanEvent` and `IllegalPlanTransition` in `arbora/api/invoke/plan.py` carry the plan lease machine.

## State machine: review-take

Row: `ARBORA-OPS-R918.62`. Owner: `ReviewTakeMachine` in `arbora/access/review_take.py` (planned). One stored field `state` with holder, end and revision. The decision itself is the lease transition of `ARBORA-OPS-R918.3`.

| From | Event | To |
|---|---|---|
| `Open` | `take` | `Taken` |
| `Taken` | `extend` | `Taken` |
| `Taken` | `hand_on` | `Taken` |
| `Taken` | `release` | `Open` |
| `Taken` | `first_approval` | `Open` |
| `Taken` | `time_ended` | `Open` |
| `Open` | `close` | `Closed` |
| `Taken` | `close` | `Closed` |

- Initial: `Open`; an item without a record is open.
- Terminal: `Closed`; the item was decided or has expired.
- Refusal: `REVIEW_TAKEN` with the holder and the end; the record stays as it was.
- Illegal pairs: every pair that is not in the table, and `extend`, `hand_on` or `release` by a person who is neither holder nor administrator.

## State machine: approval-count

Row: `ARBORA-OPS-R918.3.1`. Owner: `ApprovalCount` in `arbora/access/approval_count.py` (planned). The state follows from the decision records and the lease; no field stores it a second time.

| From | Event | To |
|---|---|---|
| `None` | `approve_first` | `One` |
| `One` | `approve_other_person` | `Complete` |
| `None` | `refuse` | `Refused` |
| `One` | `refuse` | `Refused` |
| `None` | `time_ended` | `Expired` |
| `One` | `time_ended` | `Expired` |

- Initial: `None`.
- Terminal: `Complete`, `Refused` and `Expired`.
- Refusal: `ALREADY_APPROVED_BY_YOU` for the same person in `One`, `ALREADY_DECIDED` in a terminal state.
- Illegal pairs: every pair that is not in the table.

## Emergency stop

The state is the machine `work-halt` of the engine ([work-halt.md](contracts/work-halt.md)). Arbora stores no copy. The file of `ARBORA-OPS-R022.2.32` is a second source that can only stop. The stop is on when the engine or the file says so.
