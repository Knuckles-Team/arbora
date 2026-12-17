# Workspace host

Seam between `ARBORA-OPS` and the workspace connector. Owner rows: `CONN-WORKSPACE-CONNECTOR-HOST-R002.2`, `HOST-R005.5`, `PROCESSES-R005.2` and `PROCESSES-R006.1` in the connector repository, and `ARBORA-OPS-R995.1`, `.2`, `.3`, `.6` and `.7` in this repository.

Provider: workspace-connector CONN-WORKSPACE-CONNECTOR-HOST-R002.2
Provider: workspace-connector CONN-WORKSPACE-CONNECTOR-PROCESSES-R006.1
Provider: workspace-connector CONN-WORKSPACE-CONNECTOR-HOST-R005.5
Provider: workspace-connector CONN-WORKSPACE-CONNECTOR-PROCESSES-R005.2
Consumer: arbora ARBORA-OPS-R995.1
Consumer: arbora ARBORA-OPS-R995.2
Consumer: arbora ARBORA-OPS-R995.3
Consumer: arbora ARBORA-OPS-R995.6
Consumer: arbora ARBORA-OPS-R995.7

## Wire shape

Arbora reaches the host only through the fleet call path. Each `workspace.*` operation maps to one connector tool of the same name, with the verified principal and tenant as call context. The tenant is never a request field. A write carries the file revision as a precondition. The host answers the closed record of `contracts/workspace-ops.md` or one refusal.

The host declares its channel kinds in the connector handshake through `SCION-CONNECTOR-CONTROL-R962.1`. Arbora opens a channel with the kind, the workspace id and the principal, and relays frames both ways.

## Refusal codes

- `WORKSPACE_NOT_FOUND`, `WORKSPACE_STATE_ILLEGAL`, `WORKSPACE_LOCATION_UNREACHABLE`, `ENVIRONMENT_UNRESOLVED`: workspace lifecycle refusals. Arbora passes them through.
- `PATH_ESCAPES_ROOT`, `FILE_NOT_FOUND`, `FILE_CONFLICT`, `FILE_TOO_LARGE`: file refusals. A write that holds a stale revision answers `FILE_CONFLICT`.
- `WORKSPACE_TRUST_REQUIRED`: a process start in an `Untrusted` workspace.
- `PORT_NOT_FORWARDED`: the port is not forwarded for this principal.
- `CHANNEL_KIND_UNKNOWN`: the host does not declare the requested kind.

## Authoritative types

- The connector tool schemas of the workspace connector (planned).
- The `ChannelSpec` model of `SCION-CONNECTOR-CONTROL-R962.1`.
- `arbora/api/ops/workspace.py` (planned): the arbora side of each call.

## Test vectors

- `tests/api/test_workspace_ops.py::test_each_workspace_operation_registers_with_its_effect_confirm_idempotency_and_audit_class`.
- `tests/api/test_workspace_journey.py::test_served_workspace_journey_and_its_refusals`.
