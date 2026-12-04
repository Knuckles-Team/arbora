# Seam: arbora lists the engine code-intelligence reads as read-only operations

Provider: medulla MEDULLA-REPO-INGEST-R804.2
Provider: medulla MEDULLA-FEDERATED-QUERY-R654.8
Consumer: arbora ARBORA-OPS-R987

Medulla serves `CodeContext`, `CodeNavigation`, `CodeHealthSweep`, `Diagnose` and `ImpactOfChange` as engine methods. Arbora lists them as `eg.query.*` operations and adds no operation of its own.

## Wire shape

Each method takes `node:read`. `ImpactOfChange{changeset_id or (base_revision, target_revision), depth, limit, budget_tokens}` answers `ImpactAnswer{changed, closure, tests, rows, services, authors, truncated, omitted_count}`.

## Refusal codes

`PERMISSION_DENIED`, `INVALID_ARGUMENT`, `CHANGESET_UNKNOWN`, `INDEX_BASE_MISMATCH`, `CODE_DEPTH_EXCEEDED`, `CODE_ANCHOR_UNKNOWN` and `CODE_INDEX_STALE`.

## Authoritative types

- `crates/medulla-types/src/code_context.rs` in medulla
- `crates/medulla-types/src/code_impact.rs` (new) in medulla

## Test vectors

- `tests/repo_index/test_impact_of_change_served.py` (new) in medulla
- `tests/api/test_code_intelligence_ops.py` (new)
