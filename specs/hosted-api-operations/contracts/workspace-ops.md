# Workspace operations

Seam between `ARBORA-OPS` and the interfaces that host the editor package. Owner rows: `ARBORA-OPS-R946.1`, `.2`, `.5` and `.6` in this repository. The consumers are the editor package transport and the three interfaces.

Provider: arbora ARBORA-OPS-R946.1
Provider: arbora ARBORA-OPS-R946.2
Provider: arbora ARBORA-OPS-R946.5
Provider: arbora ARBORA-OPS-R946.6
Consumer: arbora-ide IDE-PACKAGE-R002.1
Consumer: overstory OVERSTORY-IDE-R001.1
Consumer: axil AXIL-CLIENT-R030.2
Consumer: understory UNDERSTORY-SURFACES-R020.2

## Wire shape

| Operation group | Scope | Effect | Answer |
|---|---|---|---|
| Reads: `workspace.list`, `.get`, `.capabilities.get`, `.files.list`, `.files.stat`, `.files.read`, `.search.text`, `.tasks.list`, `.tasks.get`, `.checks.list`, `.ports.list`, `.trust.get`, `.vcs.status`, `.vcs.diff`, `.changeset.list`, `.changeset.get`, `.changeset.impact`, `.context.get`, `.packs.list`, `.demo.get` | `workspace:read` | read | one closed record under `value` |
| Writes: `workspace.open`, `.close`, `.files.write`, `.files.create`, `.files.rename`, `.vcs.stage`, `.vcs.unstage`, `.vcs.branch`, `.vcs.switch`, `.changeset.propose`, `.changeset.discard`, `.context.set`, `.trust.set` | `workspace:write` | write, key required | one closed record |
| Destructive writes: `workspace.files.delete`, `.vcs.commit`, `.vcs.push`, `.changeset.accept_hunks` | `workspace:write` | destructive, plan confirmation | a preview, then one closed record |
| Exec: `workspace.tasks.run`, `.tasks.run_affected`, `.tasks.cancel`, `.ports.forward`, `.ports.unforward`, `.channel.open`, `.packs.admit` | `workspace:exec` | write or destructive, key required | one closed record |

Every record carries `schema_version`. The closed records are `Workspace`, `FileEntry`, `FileRead`, `FileWriteResult`, `WorkspaceContext`, `DraftChangeset`, `Hunk`, `CheckRun`, `ChannelOpen` and `WorkspaceCapabilities`.

The channel endpoint is `GET /api/v1/workspaces/{id}/channel/{kind}`, upgraded to a WebSocket. The kinds are `watch`, `terminal`, `lsp`, `dap`, `task`, `collab` and `presence`. The upgrade presents the one-use `channel_id` that `workspace.channel.open` returned, as the WebSocket subprotocol `arbora.channel.<channel_id>`. The ticket is valid 30 s and is never in the URL. `ChannelOpen` holds `channel_id`, `session_id`, `kind`, `resume_window_ms`, `max_message_bytes`, `replay_bytes` and `last_seq`. A frame is a message of the channel framing in `contracts/connector-channels.md` of `SCION-CONNECTOR-CONTROL`. The client resumes with the last sequence number it received.

## Refusal codes

- `WORKSPACE_NOT_FOUND`: the id is missing or belongs to another tenant. The answer is the same for both.
- `WORKSPACE_FORBIDDEN`: the caller has no grant on the workspace.
- `WORKSPACE_ANONYMOUS_REFUSED`: an anonymous caller asked for a write, an exec or a channel.
- `WORKSPACE_TRUST_REQUIRED` and `TERMINAL_ELEVATION_REQUIRED`: the exec rights of `ARBORA-OPS-R946.3` are missing.
- `CHANNEL_KIND_UNKNOWN`, `CHANNEL_LIMIT`, `CHANNEL_RESUME_EXPIRED`, `CHANNEL_MESSAGE_TOO_LARGE`, `CHANNEL_BACKPRESSURE`: the channel bounds of `ARBORA-OPS-R946.2`.
- `CHANNEL_STATE_ILLEGAL`: a `channel_id` that is used, expired or bound to another principal, workspace or kind.
- `HOST_CONTRACT_UNSUPPORTED` and `RECORD_INVALID`: a host without the tool, or a host answer that breaks its closed model.
- `CONTEXT_TOO_LARGE` and `CONTEXT_WITHHELD`: the context rules of `ARBORA-OPS-R946.5`.
- `SCOPE_REQUIRED` and `CONFIRMATION_REQUIRED`: the existing invoke refusals of `ARBORA-OPS-R009`.
- Host refusals such as `PATH_ESCAPE` and `FILE_CONFLICT` pass through unchanged. The root variant of `ARBORA-OPS-R910` answers the same codes. With no `workspace.root` set it refuses `CONFIGURATION_MISSING`, and the detail names that setting.

## Authoritative types

- `arbora/api/ops/workspace.py` (planned): the registry entries and the closed models.
- `arbora/api/http/workspace_channel.py` (planned): the channel route.
- The editor package transport object with `invoke(op, params)` and `openChannel(kind, params)` in the `arbora-ide` repository.

## Test vectors

- `tests/api/test_workspace_ops.py::test_each_workspace_operation_registers_with_its_effect_confirm_idempotency_and_audit_class`.
- `tests/api/test_workspace_channel.py::test_channel_admission_bounds_resume_cap_and_revocation`.
- `tests/api/test_workspace_context.py::test_context_expires_after_60_seconds_redacts_secrets_and_refuses_oversize`.
- `tests/api/test_workspace_capabilities.py::test_capabilities_hold_profiles_shortcuts_versions_and_limits_and_no_credential`.
