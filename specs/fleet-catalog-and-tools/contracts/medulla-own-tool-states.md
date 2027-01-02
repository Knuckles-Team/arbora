# Seam: The life of a made tool

Seam between the own tool operations in this repository and the engine. Owner row: `MEDULLA-TYPED-PACKS-R109.12`.

Provider: medulla MEDULLA-TYPED-PACKS-R109.12
Consumer: arbora ARBORA-FLEET-R175.6

## Wire shape

A tool version moves only along the declared table of the engine: draft, tried, in use, set aside, withdrawn, erased.

## Refusal codes

- `TRANSITION_REFUSED` for a move that the table does not declare.

## Authoritative types

- The stored classes of the engine.

## Test vectors

- `tests/fleet/test_own_tools.py::test_the_operations_move_own_tools_only` (planned).
