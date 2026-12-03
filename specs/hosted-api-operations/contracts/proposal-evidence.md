# Contract — evolution proposal evidence and progress

Provider: arbora ARBORA-OPS-R981
Consumer: arbora ARBORA-OPS-R981
Provider: medulla MEDULLA-DECISION-ENGINE-R817.1
Consumer: overstory OVERSTORY-APPS-R004.7.2
Consumer: overstory OVERSTORY-APPS-R004.7.5
Consumer: overstory OVERSTORY-APPS-R004.7.6
Consumer: overstory OVERSTORY-APPS-R032.2
Consumer: overstory OVERSTORY-APPS-R032.5
Consumer: overstory OVERSTORY-APPS-R032.6
Consumer: overstory OVERSTORY-APPS-R004.9.1
Consumer: overstory OVERSTORY-APPS-R004.9.2

## Wire shape

- `evolution.proposals.list` items carry `revision`, `subject_kind`, `technique`, `arm`, `config_digest`, `source_run_ids`, `trace_digests` (one per run id, in order), `progress_state`, `coverage`, `metric_window` and `schema_revision` beside `id`, `state` and `digest`.
- `technique`, `arm` and `config_digest` join a proposal to `evolution.proposals.metrics`; `source_run_ids` join it to `runs.get`.

## Refusal codes

- `UNAVAILABLE` for a missing or malformed field; the engine removes run ids the caller may not read.

## Authoritative types

The engine's `RevisionProposalList` rows.

## Test vectors

`tests/api/test_evolution_served.py::test_proposal_rows_carry_runs_traces_progress_and_metric_keys`.
