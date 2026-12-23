# Seam: outputs of a run

Provider: medulla MEDULLA-ORCH-VOCAB-R822
Provider: medulla MEDULLA-ORCH-VOCAB-R823
Provider: meristem MERISTEM-HARNESS-CYCLE-R106
Consumer: arbora ARBORA-OPS-R021.4.10
Consumer: arbora ARBORA-OPS-R021.4.11
Consumer: arbora-city CITY-AGENTS-R015

The harness names what a run made, arbora commits it with the end of the run, and the engine keeps and serves it.

## Wire shape

- From the harness: `result.outputs` of `graph_complete`: `[{title, digest, media_type, kind?, uri?, server?, step_index?}]` and `result.outputs_dropped`.
- To the engine: `outcome_bundle.artifacts`: `[{artifact_ref, digest, kind, size_bytes, classification, title, step_index?, media_type?}]`. `artifact_ref` names a staged blob, which holds the bytes or the locator `{uri, server}`. Arbora sends the kind `other` when the output has none.
- To the caller: `runs.outputs` `{run_id, task_id, cursor?}` -> `{availability, outputs: [{output_id, kind, title, author_agent_id, step_index, created_at_ms, ref, readable}], next_cursor}`. `ref` is the `artifact_ref` of the engine.

## Refusal codes

- `RUN_OUTPUT_INVALID`: an output has no title or no digest; the run stays open.
- `INVALID_ARGUMENT`: the cursor is malformed. An engine answer of `CURSOR_INVALID` becomes this code.
- `UNAVAILABLE`: the engine does not serve the read.

## Authoritative types

`OutcomeArtifactRef` of the engine, `RunResult` of the harness and the result model in `arbora/api/ops/runs.py`.

## Test vectors

`tests/a2a/test_run_outputs_commit.py` (new) and `tests/api/test_runs_served.py`.
