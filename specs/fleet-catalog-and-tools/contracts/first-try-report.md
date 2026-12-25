# Contract — first-try report

Provider: arbora ARBORA-FLEET-R094.4
Provider: arbora ARBORA-FLEET-R094.5
Provider: arbora ARBORA-FLEET-R092
Consumer: pipelines PIPE-GATES-R107
Consumer: pipelines PIPE-GATES-R107.1
Consumer: pipelines PIPE-GATES-R107.4

## Wire shape

The harness writes one JSON document, `report.json`, with sorted keys: `schema`, `profile`, `suite_digest`, `engine_version`, `state`, `overall`, `families`, `areas`, `failures`, `dedicated_tool_candidates` and `regressions`. `state` is one of `queued`, `running`, `scored` and `failed`; the release gate adds `passed` and `failed` after the verdict. The same file is defined from the consumer side in the gates spec contract `mcp-first-try-report`.

## Refusal codes

`EVAL_PROFILE_INVALID`, `EVAL_ENDPOINT_UNSET`, `EVAL_TARGET_NOT_ARBORA_CITY`, `EVAL_TRANSCRIPT_STALE`, `EVAL_COVERAGE_INCOMPLETE` and `ILLEGAL_TRANSITION`, each naming the field that failed.

## Authoritative types

The report model and its published JSON schema live in `arbora/evals/report.py`, defined by `ARBORA-FLEET-R094.4`.

## Test vectors

`tests/evals/test_report_contract.py::test_report_validates_against_the_published_schema_and_lists_regressions` holds the vectors.
