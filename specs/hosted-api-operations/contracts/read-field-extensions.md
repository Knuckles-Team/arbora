# Read field extensions

Seam between engine facts and the added fields of served reads: machine capacity, tenant graphs, schedules, tasks, evaluation scores, ingest records and event attributes. Each field is passed through as served and no arithmetic is done in arbora.

Provider: medulla MEDULLA-DECISION-ENGINE-R711.3
Provider: medulla MEDULLA-TYPED-PACKS-R710
Provider: medulla MEDULLA-INGEST-WORKER-R003.10
Provider: medulla MEDULLA-FEDERATED-QUERY-R745
Consumer: arbora ARBORA-OPS-R969
Consumer: arbora ARBORA-OPS-R972
Consumer: arbora ARBORA-OPS-R976

## Wire shape

- `skill_eval_report` scoped to one agent returns `{ score, sample_count }`.
- Drift classification returns one of `compatible`, `widening`, `narrowing`, `rename` or `breaking`.
- A quarantine receipt holds `{ record_id, source_id, reason_code, at_ms }` and no payload.
- A `query` observer event carries the string attributes `source_count`, `sources`, `excluded` and `duration_ms`.

## Refusal codes

- `NOT_FOUND`: an agent or graph the caller cannot see.
- `SCOPE_REQUIRED`: the caller lacks the read scope.
- `UNAVAILABLE`: the engine arm is not bound.

## Authoritative types

- The engine result types named by each provider row.
- `arbora/api/ops/skills_eval.py`, `arbora/api/ops/ingest.py` and `arbora/api/ops/events.py` (planned by the rows above).

## Test vectors

- `tests/api/test_skills_eval_ops.py` and `tests/api/test_ingest_ops.py`.
- `tests/api/test_observer_events_served.py`.
