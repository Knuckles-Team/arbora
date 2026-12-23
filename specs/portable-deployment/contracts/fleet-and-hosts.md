# Seam: fleet rollout, expansion and host runs

Provider: scion-sdk SCION-CONNECTOR-BUILDER-R020.9
Consumer: arbora ARBORA-DEPLOY-R611.2
Provider: scion-sdk SCION-CONNECTOR-BUILDER-R013
Consumer: arbora ARBORA-DEPLOY-R611.2
Provider: tunnel-manager CONN-TUNNEL-MANAGER-INVENTORY-R006
Consumer: arbora ARBORA-DEPLOY-R612.1
Provider: tunnel-manager CONN-TUNNEL-MANAGER-INVENTORY-R008.2
Consumer: arbora ARBORA-DEPLOY-R612.1
Provider: medulla MEDULLA-MACHINE-R006
Consumer: arbora ARBORA-DEPLOY-R612.1
Provider: systems-manager CONN-SYSTEMS-MANAGER-CONNECTOR-CONTENT-R019
Consumer: arbora ARBORA-DEPLOY-R612.2
Provider: medulla MEDULLA-MACHINE-R004
Consumer: arbora ARBORA-DEPLOY-R612.4
Provider: medulla MEDULLA-MACHINE-R002
Consumer: arbora ARBORA-DEPLOY-R613.1
Provider: systems-manager CONN-SYSTEMS-MANAGER-CONNECTOR-CONTENT-R020
Consumer: arbora ARBORA-DEPLOY-R614
Provider: container-manager-mcp CONN-CONTAINER-MANAGER-MCP-R038.1
Consumer: arbora ARBORA-DEPLOY-R612.3
Provider: container-manager-mcp CONN-CONTAINER-MANAGER-MCP-R038.2
Consumer: arbora ARBORA-DEPLOY-R612.3
Provider: container-manager-mcp CONN-CONTAINER-MANAGER-MCP-R038.3
Consumer: arbora ARBORA-DEPLOY-R612.3
Provider: systems-manager CONN-SYSTEMS-MANAGER-CONNECTOR-CONTENT-R021
Consumer: arbora ARBORA-DEPLOY-R612.3
Provider: openbao-mcp CONN-OPENBAO-MCP-DATA-PLATFORM-OPERATIONS-R001.2
Consumer: arbora ARBORA-DEPLOY-R612.3

## Wire shape

Every call goes through `fleet.call` with the caller's identity. The host reads return facts and digests. The host changes take one part and return its receipt. The builder calls take the brief and return the gate results. A credential travels as a reference. A provider is found by its declared capability: `host.join`, `host.monitor` or `host.reach`.

## Refusal codes

Provider codes pass through unchanged. Arbora adds the codes of the rows, for example `HOST_KEY_MISMATCH`, `HOST_STEP_FAILED`, `RELEASE_SOURCE_MISMATCH` and `BACKUP_MISSING`.

## Authoritative types

The run types are in [../data-model.md](../data-model.md). The machine record is the engine's. The brief is the builder's.

## Test vectors

`tests/api/test_fleet_rollout_served.py`, `tests/api/test_host_add_served.py`, `tests/api/test_host_rebuild_served.py` and `tests/api/test_expansion_served.py` (all planned) hold the vectors with fixture providers.
