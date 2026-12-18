# Seam: Typed pack classes

Seam between `ARBORA-FLEET-R131` in this repository and Medulla. Owner rows: `MEDULLA-TYPED-PACKS-R105.10.4` in the medulla repository.

Provider: medulla MEDULLA-TYPED-PACKS-R105.10.4
Consumer: arbora ARBORA-FLEET-R131

## Wire shape

The engine's core ontology names hosts as `core#Machine`. `core#InfrastructureHost` is retired to it, and `core#Host` is not a class.

## Refusal codes

- None: the fixture test fails instead of refusing a call.

## Authoritative types

- Medulla core ontology classes of the installed pack.
- `tests/fleet/fixtures/city_coverage_manifest.json`: the anchors of the city coverage fixture.

## Test vectors

- `tests/fleet/test_city_coverage_classes_live.py::test_every_anchor_is_a_live_class`.
