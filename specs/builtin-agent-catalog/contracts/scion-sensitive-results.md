# Contract — sensitive result mark

Provider: scion-sdk SCION-CONNECTOR-CONTROL-R995.2
Consumer: arbora ARBORA-BUILTIN-R090.8

## Wire shape

A tool declaration carries `sensitive_result`, a set of one or more of `health`, `location`, `finance` and `contact`. Arbora reads the set from the held tool facts and stores a reference and a digest in place of the value.

## Refusal codes

None at the seam. A connector with an unmarked sensitive field fails its own certification with `SENSITIVE_RESULT_UNMARKED`.

## Authoritative types

The closed enum in the connector SDK.

## Test vectors

`tests/builtin_agents/test_sensitive_run_records.py` (planned) uses one marked and one unmarked fixture tool.
