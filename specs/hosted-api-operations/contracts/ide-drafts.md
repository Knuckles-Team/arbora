# Draft changesets for the editor review view

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `source-changesets/contracts/ide-drafts.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-SCM-R020
Provider: medulla MEDULLA-SCM-R020.5
Provider: medulla MEDULLA-SCM-R020.1
Provider: medulla MEDULLA-SCM-R020.2
Provider: medulla MEDULLA-SCM-R004
Provider: medulla MEDULLA-SCM-R020.3
Provider: medulla MEDULLA-SCM-R008
Provider: medulla MEDULLA-SCM-R020.4
Consumer: arbora ARBORA-OPS-R944
Consumer: arbora ARBORA-OPS-R944.1
Consumer: arbora ARBORA-OPS-R944.2
Consumer: arbora ARBORA-OPS-R944.3
Consumer: arbora ARBORA-OPS-R944.8

## Wire shape

- `ARBORA-OPS-R944.1`: four operations: `submit` and `discard` verb write scope `graph:write`; `get` and `list` verb ask scope `graph:read`; the engine body is returned unchanged. Wire change: yes (four operations).
- `ARBORA-OPS-R944.2`: operation `workspace.changeset.accept` (verb write, effect WRITE, scope `graph:write`, `Idempotency.KEY_REQUIRED`, `AuditClass.EVENT`). Wire change: yes (one operation).
- `ARBORA-OPS-R944.3`: operations `workspace.changeset.preview` and `workspace.changeset.tree` (verb ask, scope `graph:read`). Wire change: yes (two operations).
- `ARBORA-OPS-R944.8`: operation `workspace.changeset.gates` (verb act, effect WRITE, scope `lifecycle:write`, idempotency key). Wire change: yes (one operation).

## Refusal codes

- `DRAFT_NOT_FOUND`: the draft is absent or belongs to another tenant or principal.
- `DRAFT_STATE_ILLEGAL`: the event is not legal in the draft state; any call on a discarded or accepted draft refuses with it.
- `CHANGESET_INVALID`: a request bound is broken; the engine checks it before any store read and names the first failing field.
- `WORKSPACE_NOT_FOUND`: `submit` names a workspace that is absent or belongs to another tenant.
- `PATH_WRITE_DENIED`: a hunk path lacks the write grant of `MEDULLA-SCM-R007`.
- `AGENT_RUN_TRACE_MISSING`: the run trace check of `MEDULLA-SCM-R012` fails.
- `RUN_TRACE_UNKNOWN`: `run_trace_id` names no trace.
- `HUNK_STALE`: a chosen hunk no longer merges on the head; the message reads `HUNK_STALE: hunks=<ids> head=<commit id>` and nothing lands.
- `REVISION_NOT_ON_CHAIN`: the base revision is not on the repository chain.
- `BLOB_NOT_FOUND`: a blob of a chosen hunk is absent.
- `CHANGESET_REQUIREMENT_MISSING`: a requirement of the accept path is missing.
- `PATH_READ_DENIED`: a path lacks the read grant of `MEDULLA-SCM-R007`.

## Authoritative types

- `ARBORA-OPS-R944.1`: `SubmitParams` (`repo`, `branch`, `workspace_id: str | None`, `base_rev`, `message`, `reason`, `spec_rows: list[str]`, `files: list[DraftFile]`, `run_trace_id: str | None`); `DraftFile` (`path`, `op: Literal["add","modify","delete"]`, `base_blob`, `proposed_blob`, `mode: Literal["100644","100755","120000"]`); `ListParams` (`workspace_id`, `repo`, `states`, `limit: int = 50`, `cursor`); `DiscardParams` (`draft_id`, `hunk_ids`). Models use `extra="forbid"`.
- `ARBORA-OPS-R944.2`: `AcceptParams` (`draft_id: str`, `hunk_ids: list[str]`, `message: str`) with `extra="forbid"`; answer `AcceptResult` (`changeset: dict`, `draft: dict`).
- `ARBORA-OPS-R944.3`: `PreviewParams` (`draft_id: str | None`, `hunk_ids: list[str] | None`, `repo`, `branch`, `base_rev`, `paths: list[PathOp] | None`); `TreeParams` (`repo`, `branch`, `path`, `draft_id: str | None`).
- `ARBORA-OPS-R944.8`: `GatesParams` (`draft_id: str`, `hunk_ids: list[str] | None`); answer `{verdicts: list[dict], withheld: int}`.

## Test vectors

- `tests/api/test_workspace_changesets_served.py::test_submit_get_list_discard_pass_the_engine_bodies_and_list_shows_the_callers_drafts_only`.
- `tests/api/test_workspace_changesets_served.py::test_accept_lands_one_changeset_and_a_stale_hunk_lands_nothing`.
- `tests/api/test_workspace_changesets_served.py::test_preview_by_draft_and_by_paths_and_the_tree_flags_draft_and_stale_entries`.
- `tests/api/test_workspace_changesets_served.py::test_gates_return_the_verdict_records_with_the_draft_id_and_do_not_gate_accept`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
