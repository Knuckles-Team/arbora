# Contract — use cases of the diet planner

Provider: knuckles-team.github.io ORG-CATALOGUE-R032.4
Provider: knuckles-team.github.io ORG-CATALOGUE-R032.5
Consumer: arbora ARBORA-BUILTIN-R090.3

## Wire shape

Each case is one record of the published use-case catalogue: its id, its question, its phases with the agent and the tools, its approvals and its guard. Arbora serves the record as a use-case prompt under the id `log-what-i-ate` or `am-i-on-track` and changes nothing in it.

## Refusal codes

The run passes `CAPABILITY_UNAVAILABLE` through when a named capability has no provider. The catalogue checks its own records before it publishes them.

## Authoritative types

The case record of the use-case catalogue of the organisation.

## Test vectors

`tests/builtin_agents/test_diet_planner.py` (planned) reads both records from a fixture copy of the catalogue.
