# Engine changesets for the workspace

Seam between `ARBORA-OPS` and Medulla. Owner rows: `MEDULLA-SCM-R020.1` to `MEDULLA-SCM-R020.4` in the medulla repository, and `ARBORA-OPS-R995.1` and `.8` in this repository.

Provider: medulla MEDULLA-SCM-R020.1
Provider: medulla MEDULLA-SCM-R020.2
Provider: medulla MEDULLA-SCM-R020.3
Provider: medulla MEDULLA-SCM-R020.4
Consumer: arbora ARBORA-OPS-R995.1
Consumer: arbora ARBORA-OPS-R995.8

## Wire shape

| Operation | Engine method | Answer |
|---|---|---|
| `workspace.changeset.propose` | `SubmitDraft` with blob digests, never file content | the stored draft |
| `workspace.changeset.get` | `GetDraft{draft_id}` | the draft and its hunks |
| `workspace.changeset.list` | `ListDrafts{workspace_id?, repo?, states?, limit, cursor?}` | at most 100 summaries without path or line text |
| `workspace.changeset.discard` | `DiscardDraft{draft_id}` | the discarded draft state |
| `workspace.changeset.accept_hunks` | `AcceptHunks{draft_id, hunk_ids, message, idempotency_key}` | the committed changeset receipt and the remaining open hunks |
| `workspace.changeset.impact` | `PreviewImpact{draft_id, hunk_ids?}` or `PreviewImpact{repo, branch, base_rev, paths[{path, op}]}` | callers, covering tests, spec rows touched and the gate selection |
| `workspace.tasks.run_affected` | `PreviewImpact{draft_id, hunk_ids?}`, then `RunDraftGates{draft_id, hunk_ids?}`, then host tasks | one `CheckRun` per verdict and per matched task |

`PreviewImpact` takes exactly one of `draft_id` and `paths`, with at most `draft_max_files` paths. The tenant is the verified tenant and is never a request field. Arbora sends the caller's own claims. A pinned engine release without the method makes arbora refuse `UNAVAILABLE` and send nothing.

## Refusal codes

- `HUNK_STALE`: a chosen hunk no longer applies to the current head. The remaining hunks stay open.
- `DRAFT_NOT_FOUND`: the draft is missing, discarded or another principal's. The answer is the same for all three.
- `DRAFT_STATE_ILLEGAL`: the draft is not open.
- `PATH_WRITE_DENIED`: a hunk path has no write grant. Arbora passes the engine code through unchanged.
- `PATH_READ_DENIED`: the caller has no read grant on a path of the draft tree. `RunDraftGates` and `ReadTree` refuse it. `PreviewImpact` leaves such hunks out and counts them as `withheld`.
- `REVISION_NOT_ON_CHAIN`: the `base_rev` of a `paths` request is not on the branch chain. `PreviewImpact` refuses it.
- `CHANGESET_INVALID` and `SOURCE_CONFLICT`: an empty or unknown `hunk_ids` list, or a conflicting accept. Arbora passes both through. `PreviewImpact` also refuses `CHANGESET_INVALID` when both or neither of `draft_id` and `paths` are set.

## Authoritative types

- Medulla `DraftChangeset`, `AcceptHunksRequest` and `PreviewImpactRequest` (planned).
- `arbora/api/ops/workspace.py` (planned): the handlers.

## Test vectors

- `tests/api/test_workspace_run_affected.py::test_run_affected_runs_only_the_engine_selected_tasks`.
- `tests/api/test_workspace_ops.py::test_each_workspace_operation_registers_with_its_effect_confirm_idempotency_and_audit_class`.
