# Seam: agent facts of fleet tools

Provider: scion-sdk SCION-CONNECTOR-CONTROL-R961.9
Consumer: arbora ARBORA-FLEET-R137.1
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R961.9
Consumer: arbora ARBORA-FLEET-R137.2
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R961.6
Consumer: arbora ARBORA-FLEET-R137.1
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R961.3
Consumer: arbora ARBORA-FLEET-R137.5
Provider: scion-sdk SCION-CONNECTOR-CONTROL-R960.1
Consumer: arbora ARBORA-FLEET-R137.5

## Wire shape

The contracts document of the pack, `ontology://<connector>/contracts.ttl` and its numbered parts, holds the facts:

```turtle
u:prompt:demo-steward a kg:Prompt ; sc:usesTool u:tool:demo_update_item ; sc:actsWithTool u:tool:demo_update_item .
u:coverage:agents a sc:AgentCoverage ; sc:coverageDigest "<64 hex>" ; sc:recordedDigest "<64 hex>" .
```

`u:` is `urn:scion:<connector>:`. A gated action is `u:action:<tool>.<action>` with `kg:partOf` to its tool. The declaration `connector://resources` holds `surfaces.agents` as `{count, sha256}`, and `sha256` equals `sc:coverageDigest`. `sc:recordedDigest` is absent when the package was not built as a wheel.

## Refusal codes

Arbora reports `AGENT_COVERAGE_ABSENT`, `AGENT_COVERAGE_DIGEST_MISMATCH`, `AGENT_EFFECT_MISMATCH` and `ACTING_AGENT_COUNT` in the pass report and the census. A query that has no answer in time is `AGENT_FACTS_UNAVAILABLE`. None of them fails an onboarding pass.

## Authoritative types

The vocabulary `scion_sdk/ontology/surface_contract.ttl` of the connector SDK. Arbora holds no copy.

## Test vectors

`tests/fleet/test_agent_coverage.py` (planned) holds one pack per state. The provider vector is `tests/test_agent_coverage.py::test_the_pack_facts_equal_the_coverage_table`.
