# Heal tool seam

Seam between `ARBORA-MONITORING` and the container manager connector. Owner rows: `CONN-CONTAINER-MANAGER-MCP-R030` to `CONN-CONTAINER-MANAGER-MCP-R036` in the connector repository and `ARBORA-MONITORING-R021` in this repository.

Provider: container-manager-mcp CONN-CONTAINER-MANAGER-MCP-R030
Provider: container-manager-mcp CONN-CONTAINER-MANAGER-MCP-R033
Provider: container-manager-mcp CONN-CONTAINER-MANAGER-MCP-R035
Provider: container-manager-mcp CONN-CONTAINER-MANAGER-MCP-R036
Provider: medulla MEDULLA-DECISION-ENGINE-R704.16
Provider: container-manager-mcp CONN-CONTAINER-MANAGER-MCP-R032
Provider: container-manager-mcp CONN-CONTAINER-MANAGER-MCP-R034
Consumer: arbora ARBORA-MONITORING-R021
Consumer: arbora ARBORA-MONITORING-R023
Consumer: arbora ARBORA-MONITORING-R027

## Wire shape

Arbora calls `rollout_restart` with `expected_image_digest` and a `heal_key` of case id, phase and attempt. It reads `rollout_status` with `wait_seconds`. It calls `cronjob_rerun` for one allowlisted job. A retry with the same `heal_key` returns the first receipt.

## Refusal codes

- `IMAGE_DIGEST_CHANGED`, `IMAGE_NOT_PINNED`: the connector refuses before any patch; arbora maps the second to `HEAL_TARGET_NOT_PINNED`.
- `DATA_BEARING_MISMATCH`, `APPROVAL_REQUIRED`: the connector guard; arbora does not weaken it.

## Authoritative types

- The heal receipt of `CONN-CONTAINER-MANAGER-MCP-R030`.

## Test vectors

- `tests/monitoring/test_heal.py::test_restart_returns_a_status_and_history_receipt`.
- `tests/monitoring/test_heal.py::test_unpinned_workload_is_refused_before_a_patch`.
