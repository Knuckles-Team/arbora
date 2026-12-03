# Contract — usage accounting evidence, pages and the owner's query limit

Provider: arbora ARBORA-OPS-R982
Consumer: arbora ARBORA-OPS-R982
Provider: arbora ARBORA-OPS-R983
Consumer: arbora ARBORA-OPS-R983
Provider: medulla MEDULLA-ORCH-VOCAB-R820.2
Provider: medulla MEDULLA-ORCH-VOCAB-R820.3
Consumer: overstory OVERSTORY-APPS-R004.8.2
Consumer: overstory OVERSTORY-APPS-R004.8.5
Consumer: overstory OVERSTORY-APPS-R004.8.6

## Wire shape

- `usage.index.query` takes `limit` (1 to 500, default 100) and `cursor`; its answer carries `accounting_version`, `observation_interval`, `index_watermark_ms`, `source_coverage` and `next_cursor`.
- `usage.limits.read` serves the engine `UsageLiveLimits` answer: `profile_revision`, `contract_revision`, `workload`, `dataset_rows`, `query_p95_ms`, `unit`, `measurement_boundary`.

## Refusal codes

- `UNAVAILABLE` for a missing or invalid value or an engine without the method; a malformed cursor keeps the engine's `CURSOR_INVALID`.

## Authoritative types

The engine's `RunMetrics` answer and `UsageLiveLimits` answer.

## Test vectors

`tests/api/test_usage_index_served.py` (accounting evidence and limits tests).
