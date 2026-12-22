# Seam: the connection state of each connector

Provider: arbora ARBORA-FLEET-R089
Consumer: overstory OVERSTORY-APPS-R005.3

## Wire shape

The served read `fleet.connections.state` takes the optional list `servers`. It returns `{connectors: [{server, state, breaker, restart_count, mounted_tools}]}`, ordered by name. A connector with no running child has no row, and the page shows its state as not reported.

## Refusal codes

- `SCOPE_REQUIRED`: the caller does not hold the scope `mcp:discover`.

## Authoritative types

- `arbora/api/ops/fleet.py`: `ConnectionStateResult` and `ConnectionRow`.

## Test vectors

- `tests/fleet/test_connection_state_served.py::test_rows_carry_state_without_internals_or_credentials`.
