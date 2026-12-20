# Seam: retained run-checkpoint revisions (`ListRunCheckpoints`, `GetRunCheckpoint`)

Provider: medulla MEDULLA-DURABLE-KERNEL-R028.1.4
Consumer: arbora ARBORA-A2A-R028

Arbora serves the retained revisions of a run checkpoint as two read operations. The engine owns the revisions, their retention (the last 64 per WorkItem) and the digests; arbora adds no cache and no copy.

## Wire shape

Request one, the engine method `ListRunCheckpoints`, sent as the verified caller:

```json
{"tenant": "<verified tenant>", "work_item_id": "<item of the run>", "limit": 64, "cursor": "<optional>"}
```

Answer: `{"revisions": [{"revision": 17, "payload_digest": "<sha256 hex>", "phase": "<phase>", "size_bytes": 65536, "published_at_ms": 1790000000000, "lease_epoch": 3}], "next_cursor": "<optional>"}`.

Request two, the engine method `GetRunCheckpoint` with the optional field `revision` (an integer from 1). Without `revision` the method keeps its head read under the live fence. With `revision` it needs the work read scope and the item's tenant, and no live fence. Answer: the revision record above plus `content`.

The operations answer in the same shapes under the names `runs.checkpoints` (`{run_id, limit, cursor?}`) and `runs.checkpoint.get` (`{run_id, revision, include_content}`). Arbora resolves `run_id` to the WorkItem of the run under the caller's tenant before the call.

## Refusal codes

- `CHECKPOINT_REVISION_UNKNOWN`: the revision number was never published. Arbora answers `RUN_REVISION_UNKNOWN`.
- `CHECKPOINT_REVISION_PRUNED`: the revision is older than the 64 retained. Arbora answers `RUN_REVISION_PRUNED`.
- `ACCESS_DENIED`: the caller's tenant is not the run's tenant. The engine gives one body for an absent and a foreign run, and arbora passes it through.
- A pin that lacks either method makes arbora refuse `EFFECT_JOURNAL_UNAVAILABLE` naming the method, before any call.

## Authoritative types

- Provider: medulla `crates/medulla-work-types/src/run_checkpoint.rs` and `crates/medulla-work-store/src/redb_store/work_item/checkpoint.rs` (retention constant `SHORT_TERM_MAX_REVISIONS`).
- Consumer: arbora `arbora/a2a/checkpoint.py` (`EngineRunCheckpoints`) and `arbora/api/ops/run_checkpoints.py` (new).

## Test vectors

- Consumer: `tests/a2a/test_run_checkpoint_journal_served.py::test_effect_journal_and_revision_reads_through_the_door` (new) and `tests/a2a/test_run_checkpoint_bench.py::test_revision_reads_and_journal_meet_the_latency_targets` (new).
- Provider: the bench `benches/run_checkpoint.rs` and the tests of `MEDULLA-DURABLE-KERNEL-R028.1.4` in the medulla repository.
