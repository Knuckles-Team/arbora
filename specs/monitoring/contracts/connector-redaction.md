# Connector result redaction seam

Seam between `ARBORA-MONITORING` and the connector SDK. Owner row: `SCION-CONNECTOR-CONTROL-R025.7.1` in the SDK repository and `ARBORA-MONITORING-R032` in this repository.

Provider: scion-sdk SCION-CONNECTOR-CONTROL-R025.7.1
Consumer: arbora ARBORA-MONITORING-R032

## Wire shape

Every served connector result passes the SDK redaction. A redacted value is replaced and the line is marked `redacted`. Arbora applies its own pass again before it stores a finding or sends a notice.

## Refusal codes

- `CASE_EVIDENCE_MISSING`: a finding that is empty after redaction is dropped.

## Authoritative types

- `arbora/monitoring/redact.py`: `redact`.

## Test vectors

- `tests/monitoring/test_redact.py::test_secret_in_a_log_line_is_redacted_before_storage`.
