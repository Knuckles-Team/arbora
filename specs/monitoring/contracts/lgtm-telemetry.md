# Telemetry query seam

Seam between `ARBORA-MONITORING` and the lgtm connector. Owner rows: `CONN-LGTM-MCP-TELEMETRY-R001` to `CONN-LGTM-MCP-TELEMETRY-R018` in the connector repository and `ARBORA-MONITORING-R008` in this repository.

Provider: lgtm-mcp CONN-LGTM-MCP-TELEMETRY-R018
Provider: lgtm-mcp CONN-LGTM-MCP-TELEMETRY-R008
Provider: lgtm-mcp CONN-LGTM-MCP-TELEMETRY-R014
Provider: lgtm-mcp CONN-LGTM-MCP-TELEMETRY-R015
Consumer: arbora ARBORA-MONITORING-R008
Consumer: arbora ARBORA-MONITORING-R026
Consumer: arbora ARBORA-MONITORING-R033

## Wire shape

Arbora calls the connector through `fleet.call`. The alert read is `lgtm_get_alerts`. The typed tools are `lgtm_metrics` (methods `query`, `range`, `alert_history`, `verify`), `lgtm_logs`, `lgtm_traces`, `lgtm_rules`, `lgtm_alertmanager` (methods `status`, `receivers`, `evidence`, `create_silence`, `acknowledge`, `unsilence`, `propose_receiver`, `heartbeat`) and `lgtm_grafana` (methods `create_annotation`, `list_annotations`). Arbora bounds are a window of at most 6 hours and a limit of at most 2000 lines or 5000 samples, and these are tighter than the connector bounds. A result carries the digest of its body. The method `verify` takes `query`, `window_secs`, `comparison`, `threshold`, `for_secs` and the alert `fingerprint`. It answers `pass` or `fail` with `alert_state` and `evidence`. Only `pass` with `alert_state` `absent` resolves a case (`ARBORA-MONITORING-R026`). The silence methods refuse with `SILENCE_PROTECTED`, `SILENCE_CASE_UNKNOWN` and `SILENCE_BOUND_EXCEEDED`, and arbora keeps those codes (`ARBORA-MONITORING-R033`).

## Refusal codes

- `QUERY_BOUND_EXCEEDED`: arbora refuses before the call when a bound is passed.
- `NOT_FOUND`: the connector reports no such record.

Arbora refuses a finding without a citation.

## Authoritative types

- `arbora/monitoring/evidence.py`: `QueryBound`, `Finding`.

## Test vectors

- `tests/monitoring/test_evidence.py::test_query_over_the_bound_is_refused`.
- `tests/monitoring/test_reconcile.py::test_missing_fingerprint_is_stored_once`.
