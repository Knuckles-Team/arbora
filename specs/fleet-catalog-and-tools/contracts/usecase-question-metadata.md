# Seam: machine-readable use-case questions

Provider: .github ORG-CATALOGUE-R012.3
Consumer: arbora ARBORA-FLEET-R099
Consumer: arbora ARBORA-FLEET-R099.1
Consumer: arbora ARBORA-FLEET-R099.5

## Wire shape

Each catalogue question is one JSON metadata block. The block carries the question `id`, its `class` (native, single-connector, two-connector or multi-connector), its `required connectors` (empty for a native question), the `agent prompts` it uses, its competency query, its hop dependency graph and its approval steps. The block validates against the catalogue repository's `contracts/usecase-question.schema.json`. arbora bundles the validated questions and serves each as a prompt named `usecase/<question-id>`.

## Refusal codes

`QUESTION_METADATA_INVALID` — the provider's build refuses a question block that fails its schema. `CATALOGUE_INVALID` — arbora's build refuses a bundled catalogue that fails the same validation. `USECASE_UNKNOWN` — arbora refuses a prompt get for a question the bundle does not hold.

## Authoritative types

The provider owns the schema and the question blocks in the catalogue repository. The consumer reads the bundled catalogue through the prompt loading of `arbora/content.py` and serves the prompts through `arbora/mcp_server/backing/arbora_surface.py`.

## Test vectors

The provider vector is `tests/test_catalogue_schema.py::test_every_question_block_validates` in the catalogue repository. The consumer vectors are the planned tests of `ARBORA-FLEET-R099.1` and `ARBORA-FLEET-R099.5` in arbora's `test-spec.md`.
