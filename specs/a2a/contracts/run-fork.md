# Seam: fork a run from a retained revision (`ForkRunCheckpoint`)

Provider: medulla MEDULLA-DURABLE-KERNEL-R028.1.5
Provider: meristem MERISTEM-RUN-R025
Consumer: arbora ARBORA-A2A-R029

The engine copies one retained revision into a new WorkItem and records where it came from. The harness restores the new run from that copy, applies the optional state patch and exposes the retained revisions with their phases. Arbora serves the preview and the execute, owns the fork record and the approval, and starts the new run.

## Wire shape

Engine call `ForkRunCheckpoint`, sent as the verified caller:

```json
{"work_item_id": "<source item>", "revision": 7, "new_work_item_id": "<derived from the key>", "idempotency_key": "<key>"}
```

Answer: `{"work_item_id": "<new item>", "forked_from": {"work_item_id": "<source item>", "revision": 7}, "head_digest": "<sha256 hex>"}`. The source item and all its revisions stay unchanged and no effect receipt is copied.

Harness data (`MERISTEM-RUN-R025`): `RunCheckpointPort.list_revisions()` and the restore of one revision. Arbora builds the preview itself from that data and the task list of the run's stored plan: the steps whose output the revision holds are `kept_steps`, and every task after the revision is `will_run` with its tool and effect class. No new harness function is required. The patch rides in the new item's metadata as `state_patch` (a JSON merge patch of at most 64 KiB) and the harness applies it at the start of the new run.

## Refusal codes

- `CHECKPOINT_REVISION_UNKNOWN` and `CHECKPOINT_REVISION_PRUNED`: arbora answers `RUN_REVISION_UNKNOWN`.
- `FORK_TARGET_EXISTS`: the engine answers the stored result for the same key and refuses another source under it; arbora answers `IDEMPOTENCY_CONFLICT`.
- The revision phase `step_inflight`, read from `list_revisions()`,: arbora answers `FORK_REVISION_NOT_FORKABLE`.
- The harness refusal of a patch against the revision: arbora answers `FORK_PATCH_INVALID`.
- A pin that lacks `ForkRunCheckpoint`: arbora refuses `UNAVAILABLE` naming the method.

## Authoritative types

- Provider: medulla `crates/medulla-work-types/src/run_checkpoint.rs`; meristem `meristem/graph/checkpoint.py` and `meristem/host_ports.py`.
- Consumer: arbora `arbora/a2a/run_fork.py` (`EngineRunForks`, new) and `arbora/api/ops/run_fork.py` (new); the record machine is `ForkState` of `arbora/api/ops/chats_fork.py`.

## Test vectors

- Consumer: `tests/a2a/test_run_fork_served.py::test_fork_previews_executes_once_and_repeats_no_earlier_effect` (new) and `tests/a2a/test_run_fork_bench.py::test_fork_of_a_12_step_run_reaches_its_first_step_within_the_target` (new).
- Provider: the fork acceptance of `MEDULLA-DURABLE-KERNEL-R028.1.5` and `MERISTEM-RUN-R025` in their repositories.
