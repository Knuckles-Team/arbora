# Workspace host

Seam between `ARBORA-OPS` and the workspace host. The host is the `glebe-connector` distribution inside the repository-manager repository. It runs as a separate process from the manager. Owner rows in the repository manager: `RM-WORKSPACE-HOST-R002.2`, `HOST-R005.5`, `HOST-R001.2`, `HOST-R005.6`, `RM-WORKSPACE-PROCESSES-R005.2` and `PROCESSES-R006.1`. Owner rows in this repository: `ARBORA-OPS-R946.1`, `.2`, `.3`, `.6`, `.7` and `.9`. The manager's own process keeps the forge credentials and serves `RM-GOVERNANCE-R040.2`. The host holds no forge or release credential (`RM-WORKSPACE-HOST-R010.2`).

Provider: repository-manager RM-WORKSPACE-HOST-R002.2
Provider: repository-manager RM-WORKSPACE-PROCESSES-R006.1
Provider: repository-manager RM-WORKSPACE-HOST-R001.2
Provider: repository-manager RM-WORKSPACE-HOST-R005.6
Provider: repository-manager RM-WORKSPACE-HOST-R005.5
Provider: repository-manager RM-WORKSPACE-PROCESSES-R005.2
Provider: repository-manager RM-WORKSPACE-HOST-R005.3
Provider: repository-manager RM-GOVERNANCE-R040.2
Provider: repository-manager RM-WORKSPACE-HOST-R001.6
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R944
Provider: medulla MEDULLA-ORCH-VOCAB-R821.13
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R947
Consumer: arbora ARBORA-OPS-R946.1
Consumer: arbora ARBORA-OPS-R946.2
Consumer: arbora ARBORA-OPS-R946.3
Consumer: arbora ARBORA-OPS-R946.6
Consumer: arbora ARBORA-OPS-R946.7
Consumer: arbora ARBORA-OPS-R946.9
Consumer: arbora ARBORA-OPS-R946.11
Consumer: arbora ARBORA-OPS-R946.12

## Wire shape

Arbora reaches the host only through the fleet call path. Arbora never dials into a client machine. A `local` workspace on a desktop registers through a reverse tunnel of the tunnel connector. It can also register through the desktop's own door. Each `workspace.*` operation maps to one connector tool of the same name. The call context holds the verified principal and tenant. The tenant is never a request field. A write carries the file revision as a precondition. The host answers the closed record of `contracts/workspace-ops.md` or one refusal.

The `workspace.vcs.*` operations do not reach the host. Arbora calls one repository-manager tool for each operation, `rm_workspace_vcs_<action>`, through `fleet.call` (`RM-GOVERNANCE-R040.2`) with `checkout_id`, `fence_token`, `tenant` and the fields of `ARBORA-OPS-R946.11`. Only `rm_workspace_vcs_push` needs an approval; its reference travels in the request metadata under `arbora/approval_ref` (`ARBORA-OPS-R946.12`). Before each call the door calls the host tool `workspace_checkout_ref{workspace_id, principal}`, which answers `{checkout_id, fence_token}` to the door only and is `x-secret-bearing`. Arbora keeps the fence token server side and never returns, logs or traces it. The door pulls host audit events through the tool `workspace_audit_list` (`RM-WORKSPACE-HOST-R005.3`) and writes the receipts of `ARBORA-OPS-R946.3` itself. For a tool pack, the door fetches and hashes the pack. It then calls `workspace_packs_load{workspace_id, pack, version, digest, bytes}`. The host stores and loads the pack by digest.

The host declares its channel kinds in the connector handshake through `SCION-CONNECTOR-CONTROL-R962.1`. Arbora opens a channel with the kind, the workspace id and the principal, and relays frames both ways.

## Refusal codes

- `APPROVAL_REQUIRED`: a manager tool needs the approval of a person; the answer names the server, the tool and the digest.
- `WORKSPACE_NOT_FOUND`, `WORKSPACE_STATE_ILLEGAL`, `WORKSPACE_LOCATION_UNREACHABLE`, `ENVIRONMENT_UNRESOLVED`: workspace lifecycle refusals. Arbora passes them through.
- `PATH_ESCAPE`, `FILE_NOT_FOUND`, `FILE_CONFLICT`, `FILE_TOO_LARGE`: file refusals. A write that holds a stale `rev` answers `FILE_CONFLICT`. The host rows must say `PATH_ESCAPE`, the code that `ARBORA-OPS-R910` already serves.
- `WORKSPACE_TRUST_REQUIRED`: a process start or a pack load in an `Untrusted` workspace.
- `PORT_NOT_FORWARDED`: the port is not forwarded for this principal.
- `CHANNEL_KIND_UNKNOWN`: the host does not declare the requested kind.
- `WORKSPACE_LOCATION_UNREACHABLE`: no host is registered for the workspace, or its tunnel is down.

## Authoritative types

- The connector tool schemas of the workspace host, `glebe-connector` in the repository manager (planned).
- The `ChannelSpec` model of `SCION-CONNECTOR-CONTROL-R962.1`.
- `arbora/api/ops/workspace.py` (planned): the arbora side of each call.

## Test vectors

- `tests/api/test_workspace_ops.py::test_each_workspace_operation_registers_with_its_effect_confirm_idempotency_and_audit_class`.
- `tests/api/test_workspace_journey.py::test_served_workspace_journey_and_its_refusals`.
