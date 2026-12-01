# Workstream record

Seam between `ARBORA-HARNESS-PLUGINS` and medulla. Owner rows: `MEDULLA-IDENTITY-R723` in medulla and `ARBORA-HARNESS-PLUGINS-R004.2` in this repository.

Provider: medulla MEDULLA-IDENTITY-R723
Consumer: arbora ARBORA-HARNESS-PLUGINS-R004.2
Consumer: arbora ARBORA-HARNESS-PLUGINS-R017
Consumer: arbora ARBORA-HARNESS-PLUGINS-R017.1

## Wire shape

Arbora writes one `Workstream` node with id `workstream:<tenant>:<workspace_digest>` and the properties `tenant`, `principal`, `workspace_digest`, `opened_at_ms` and `last_active_ms`. Arbora writes one `attachedTo` edge from `client_session:<tenant>:<session_id>` to the workstream, with the edge properties `harness`, `attached_at_ms` and `detached_at_ms`. A checkpoint is one `ConversationTurn` written through `MemoryRemember` with the workstream id as the session id.

The session tool set of R017 is the workstream property `tool_set`: a list of at most 256 objects `{"server": str, "tool": str, "schema_digest": "sha256:<hex>", "loaded_at_ms": int}`, most recent last. `workstream.attach` answers it as `tools`, with the dropped entries as `dropped`: a list of `{"server", "tool", "reason"}` where `reason` is `gone` or `denied`.

## Refusal codes

- `PRINCIPAL_MISMATCH`: the write names a principal other than the verified caller.
- `NOT_FOUND`: the workstream is absent or belongs to another principal; arbora maps it to `WORKSTREAM_NOT_FOUND`.

## Authoritative types

- Provider: the medulla workstream record of `MEDULLA-IDENTITY-R723` (the `Workstream` node and `attachedTo` edge).
- Consumer: `arbora/harness_plugins/` workstream operations (`workstream.attach`, `workstream.checkpoint`, `workstream.tools.record`).

## Test vectors

- `tests/api/ops/test_workstreams_served.py::test_two_harnesses_share_one_workstream`.
