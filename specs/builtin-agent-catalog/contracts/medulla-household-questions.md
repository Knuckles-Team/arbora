# Contract — household, training and outreach questions

Provider: medulla MEDULLA-BUSINESS-OPS-R008
Provider: medulla MEDULLA-BUSINESS-OPS-R009
Provider: medulla MEDULLA-BUSINESS-OPS-R009.4
Provider: medulla MEDULLA-BUSINESS-OPS-R010
Consumer: arbora ARBORA-BUILTIN-R090.2
Consumer: arbora ARBORA-BUILTIN-R090.3
Consumer: arbora ARBORA-BUILTIN-R090.4
Consumer: arbora ARBORA-BUILTIN-R090.6

## Wire shape

At tenant onboarding arbora puts the stored queries `household.*` and `outreach.*` from the published engine vectors and calls each by name. A judgement is `EVALUATE RULE <rule id> ASOF <milliseconds>` over rows the caller may read. An offer that may not be kept is passed with `OFFERS $offers`.

## Refusal codes

The codes of the engine pass through. An abstention of one source is named in the answer.

## Authoritative types

The stored query definitions and `RuleResult` of the engine.

## Test vectors

The served vectors of the engine test `business_ops_served_tests.rs` are the fixtures of `tests/builtin_agents/test_diet_planner.py` (planned).
