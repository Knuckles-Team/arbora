# Seam: catalogue agent coverage of the built-in prompts

Provider: root-site ORG-CATALOGUE-R023
Consumer: arbora ARBORA-FLEET-R099.4
Provider: root-site ORG-CATALOGUE-R015
Consumer: arbora ARBORA-FLEET-R099.5

## Wire shape

The catalogue names every agent as a served prompt of its owner. Every prompt under arbora's `arbora/prompts/` is one of those agents, and the catalogue gives each at least one question. arbora lists a built-in agent with its questions from first start; it adds no agent the catalogue does not name.

## Refusal codes

`AGENT_WITHOUT_CASE` and `TOOL_GROUP_WITHOUT_CASE` of the provider. Its coverage build reports a connector or an agent without a question; the consumer serves only the agents the catalogue names.

## Authoritative types

The provider owns the agents directory of the catalogue repository. The consumer's agent set is the data-only prompts under `arbora/prompts/`, served by `arbora/content.py` (`ARBORA-FLEET-R044.4`).

## Test vectors

The provider vector is `use-cases/tests/test_coverage.py::test_an_agent_or_tool_group_with_no_case_is_reported` (planned) in the catalogue repository. The consumer vector is the planned test of `ARBORA-FLEET-R099.4` in arbora's `test-spec.md`.
