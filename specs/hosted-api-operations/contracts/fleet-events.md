# Fleet events from the alert receiver

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `unified-data-plane/contracts/arbora-fleet-events.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-UNIFIED-DATA-PLANE-R760.7
Consumer: arbora ARBORA-OPS-R999

## Wire shape

- `ARBORA-OPS-R999`: route `POST /api/v1/alerts/webhook` with body `{alerts: [...]}` answering `{results: [{node_id, created: bool, code?: str}]}`; engine `CreateNodeIfAbsent`. Wire change: yes (one route).

## Refusal codes

- `ALERT_PAYLOAD_INVALID`: the webhook body is not a list of 1 to 200 alerts or an alert lacks its fingerprint, start time or status.
- `FLEET_EVENT_FINGERPRINT_MISSING`: the engine saw an alert without a fingerprint.
- `FLEET_EVENT_STATUS_DOWNGRADE`: a resolved event came back as firing on the same id.
- `FLEET_EVENT_TENANT_MISMATCH`: the tenant claim differs from the caller tenant.
- `FLEET_EVENT_FIELD_TOO_LARGE`: a summary or label value exceeds 2048 bytes.

## Authoritative types

- `ARBORA-OPS-R999`: `FleetEvent` (frozen: `node_id: str`, `tenant: str`, `source: str`, `fingerprint: str`, `starts_at: str`, `severity: str`, `subject: str`, `status: Literal["firing","resolved"]`, `summary: str`, `labels: dict[str, str]`); `to_fleet_event(alert: dict, tenant: str) -> FleetEvent`.

## Test vectors

- `tests/gateway/test_fleet_events.py::test_each_alert_becomes_one_node_and_a_refire_is_a_new_node`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
