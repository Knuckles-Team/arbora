# Incident list

Seam between the connector declarations that name an incident source and the arbora `incidents.list` read. The connector owns the severity map and the resolved states; the engine owns the core terms that hold an incident's fields.

Provider: scion-sdk SCION-CONNECTOR-CONTROL-R075.8
Provider: medulla MEDULLA-BUSINESS-OPS-R001.10
Consumer: arbora ARBORA-OPS-R977

## Wire shape

- The source is the first connector, by server name, whose declared source has a schema mapping of ontology class `Incident`. Its first tool is called with its fixed `arguments`; the records sit at `records_path`.
- `preset.incident` of the source's catalog entry carries `severity_map` and `resolved_states` (`SCION-CONNECTOR-CONTROL-R075.8`).
- The record fields that the schema mapping targets at `affectsConfigurationItem`, `incidentState` and `priority` become `subject`, `state` and the urgency that `severity_map` maps to `low`, `medium` or `high`.
- `incidentOpenedAtMs` (`MEDULLA-BUSINESS-OPS-R001.10`) is the core term that will hold the opening time; until it ships, `opened_at_ms` is null.

## Refusal codes

- `SCOPE_REQUIRED`: the caller lacks `kg:read`.
- `UNAVAILABLE`: no connector declares an incident source with those fields.

## Authoritative types

- `preset.incident` of the connector catalog in scion-sdk.
- The handler and result model of `incidents.list` in `arbora/api/ops/ecosystem.py`.

## Test vectors

- `tests/api/test_incidents_ops.py::test_incidents_list_maps_severity_and_filters_by_state`.
