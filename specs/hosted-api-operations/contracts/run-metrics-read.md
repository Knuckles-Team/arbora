# Seam: run-trace measure read (`RunMetrics`)

Provider: medulla MEDULLA-ORCH-VOCAB-R820.1
Provider: medulla MEDULLA-ORCH-VOCAB-R820.1.1
Consumer: arbora ARBORA-OPS-R059
Consumer: arbora ARBORA-OPS-R059.1
Consumer: arbora ARBORA-OPS-R061
Consumer: arbora ARBORA-OPS-R061.1

Arbora asks the engine for run-trace measures and passes the answers through. The engine owns the run traces and the arithmetic; arbora adds no measure of its own. An abstention from the engine stays an abstention.

## Wire shape

Request: the engine method `RunMetrics`, sent as the verified caller.

```json
{
  "tenant": "<verified tenant>",
  "query": "cost",
  "group_by": "technique",
  "window": {"start_ms": 0, "end_ms": 86400000},
  "technique": "<1 to 256 bytes>",
  "arm": "<1 to 256 bytes>",
  "config_digest": "<1 to 256 bytes>"
}
```

- `query` is one of `cost`, `tokens`, `solved`, `latency` or `score`.
- `group_by`, `window` and the three filter fields are optional. Arbora sends only the ones the caller named.
- `group_by` takes `technique`, `arm` or `config` beside the engine's existing groupings.

A technique measure (`evolution.proposals.metrics`) is three `RunMetrics` reads over the same `technique`, `arm` and `config_digest`: `latency`, `cost` and `score`, in that order. Arbora answers `{technique, arm, config_digest, measures: {latency, cost, score}}`, where each measure is the engine's answer unchanged.

## Refusal codes

- A filter field outside 1 to 256 bytes: the engine refuses `INVALID_ARGUMENT`, and arbora passes it through.
- An engine pin that does not serve `RunMetrics`: arbora refuses `UNAVAILABLE` before calling.
- A population with no solved run, or none reporting the asked counter: the engine abstains, and the abstention is returned as is.

## Authoritative types

- Provider: medulla `crates/medulla-types/src/run_metrics.rs` (request and answer) and `crates/medulla-h-query-read/src/query/run_metrics.rs` (the served read), spec `specs/orchestration-vocabulary/`.
- Consumer: arbora `arbora/api/ops/usage.py` (`run_metrics_request`, `run_metrics_answer`) and `arbora/api/ops/evolution_metrics.py` (`handle_evolution_metrics`).

## Test vectors

- Provider: `crates/medulla-types/src/run_metrics.rs::a_technique_measure_is_latency_cost_and_score_of_one_technique_arm_and_config` and `tests/test_run_metrics_served.py::test_run_metrics_filters_one_technique_arm_and_config` in the medulla repository.
- Consumer: `tests/api/test_evolution_metrics_served.py`.
