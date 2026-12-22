# Seam: first-agent receipt and the cold-start metric

Provider: arbora ARBORA-OPS-R898.9
Consumer: pipelines PIPE-PAGES-R127

The served operation `onboard.first_agent` returns a receipt. The cold-start evaluation of the pipelines pages reads that receipt and publishes the metric. Arbora owns the receipt shape and the operation; the pages repository owns the weekly run, the metric file and the regression rule.

## Wire shape

Answer of `onboard.first_agent`: `{run_id, wall_clock_ms, step_count, error_count, citations: [string], steps: [{name, op, ok, duration_ms}]}`. `wall_clock_ms` runs from the first step start to the answered question. `step_count` counts the registered operation calls made by the operation. `error_count` counts the refusals and failures among them. The weekly run records the median over 5 runs.

## Refusal codes

- `CONNECTOR_NOT_IN_CATALOG`, `ONBOARD_STEP_FAILED` and `ACCESS_DENIED`: a run that refuses counts as one failed run, never as a measurement of zero.

## Authoritative types

- Provider: arbora `arbora/api/ops/onboard.py` (`OnboardReceipt`, new).
- Consumer: the metric reader of the pipelines pages repository.

## Test vectors

- Provider: `tests/api/test_onboard_first_agent_served.py::test_first_agent_receipt_on_a_fresh_stack` (new).
- Consumer: the acceptance of `PIPE-PAGES-R127` in the pipelines repository.
