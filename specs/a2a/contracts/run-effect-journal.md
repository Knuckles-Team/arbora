# Seam: in-run effect journal (`MarkWorkItemEffectStarted`, `RecordEffectReceipt`)

Provider: medulla MEDULLA-DURABLE-KERNEL-R820.7
Provider: meristem MERISTEM-RUN-R027
Consumer: arbora ARBORA-A2A-R028

The harness asks its host, before a model or tool effect, to begin the effect under a key, and after the effect to resolve it with a result digest. Arbora binds that port to the engine effect-receipt methods under the lease fence of the claimed run. The engine owns the phase machine and the receipts; the harness owns the key and the decision to reuse a recorded result.

## Wire shape

Port (harness side, `MERISTEM-RUN-R027`): `effect_begin(key) -> EffectPhase` and `effect_resolve(key, result_digest) -> None`. The key is the digest of run id, plan digest, step id and attempt group.

Engine calls, sent as the host under the claim fence `{worker_id, lease_epoch, fencing_token}`:

```json
{"work_item_id": "<item>", "expected_revision": 12, "effect_key": "<key>", "worker_id": "<holder>", "lease_epoch": 3, "fencing_token": 41}
```

`MarkWorkItemEffectStarted` answers the item with `effect_phase` `Started`. `RecordEffectReceipt` adds `{"result_digest": "<sha256 hex>"}` and answers `Resolved`. A `begin` on a `Started` or `Resolved` key answers the recorded phase and the recorded result digest, and the harness does not run the effect.

## Refusal codes

- `EFFECT_UNCERTAIN`: a `Started` key without a receipt and no reconcile hook. The harness refuses the resume as it does today.
- The engine `EFFECT_RECEIPT_*` family: an illegal phase pair. Arbora passes the code through unchanged.
- `EFFECT_JOURNAL_UNAVAILABLE`: the pin lacks `RecordEffectReceipt`. Arbora binds no journal, so the harness keeps its present in-flight refusal.

## Authoritative types

- Provider: medulla `crates/medulla-work-types` (`EffectPhase`, the receipt types) and the methods of `MEDULLA-DURABLE-KERNEL-R820`; meristem `meristem/host_ports.py` (the journal port of `MERISTEM-RUN-R027`).
- Consumer: arbora `arbora/a2a/effect_journal.py` (`EngineEffectJournal`, new) and `arbora/work_items.py` (`mark_effect_started`, `record_effect_receipt`).

## Test vectors

- Consumer: `tests/a2a/test_run_checkpoint_journal_served.py::test_effect_journal_and_revision_reads_through_the_door` (new).
- Provider: the crash-injection test `tests/run_resume_exactly_once.rs` of `MEDULLA-DURABLE-KERNEL-R820.7` in the medulla repository.
