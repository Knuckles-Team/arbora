# Seam: catalogue agent coverage of the built-in prompts

Provider: .github ORG-CATALOGUE-R011
Consumer: arbora ARBORA-FLEET-R099.4

## Wire shape

The catalogue names every agent as a served prompt of its owner. Every prompt under arbora's `arbora/prompts/` is one of those agents, and the catalogue gives each at least one question. arbora lists a built-in agent with its questions from first start; it adds no agent the catalogue does not name.

## Refusal codes

None new. The provider's build refuses an agent that no use case uses with `AGENT_UNUSED`; the consumer serves only the agents the catalogue names.

## Authoritative types

The provider owns the agents directory of the catalogue repository. The consumer's agent set is the data-only prompts under `arbora/prompts/`, served by `arbora/content.py` (`ARBORA-FLEET-R044.4`).

## Test vectors

The provider vector is `use-cases/tests/test_build.py::test_the_agents_directory_comes_from_the_prompts` in the catalogue repository. The consumer vector is the planned test of `ARBORA-FLEET-R099.4` in arbora's `test-spec.md`.
