# Telemetry query seam

Seam between `ARBORA-MONITORING` and the lgtm connector. Owner rows: `CONN-LGTM-MCP-CONNECTOR-CONTENT-R001` in the connector repository (the telemetry spec `CONN-LGTM-MCP-TELEMETRY` adds the query rows; ids pending) and `ARBORA-MONITORING-R008` in this repository.

Provider: lgtm-mcp CONN-LGTM-MCP-CONNECTOR-CONTENT-R001
Consumer: arbora ARBORA-MONITORING-R008

## Wire shape

Arbora calls the connector through `fleet.call`. The alert read is `lgtm_get_alerts`. The bound query tools take a query text, a window of at most 6 hours and a limit of at most 2000 lines or 5000 samples. A result carries the digest of its body. The verify method takes the alert fingerprint, a post-check query and a window of at least 60 seconds. It answers `clear`, `not_clear` or `unknown`; only `clear` resolves a case (`ARBORA-MONITORING-R026`).

## Refusal codes

- `QUERY_BOUND_EXCEEDED`: arbora refuses before the call when a bound is passed.
- `NOT_FOUND`: the connector reports no such record.

Arbora refuses a finding without a citation.

## Authoritative types

- `arbora/monitoring/evidence.py`: `QueryBound`, `Finding`.

## Test vectors

- `tests/monitoring/test_evidence.py::test_query_over_the_bound_is_refused`.
- `tests/monitoring/test_reconcile.py::test_missing_fingerprint_is_stored_once`.
