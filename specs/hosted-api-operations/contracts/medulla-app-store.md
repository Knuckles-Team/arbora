# Seam: The stored app

Seam between the app operations in this repository and the engine. Owner rows: `MEDULLA-TYPED-PACKS-R109.13`, `MEDULLA-TYPED-PACKS-R109.10` and `MEDULLA-TYPED-PACKS-R109.11`.

Provider: medulla MEDULLA-TYPED-PACKS-R109.13
Provider: medulla MEDULLA-TYPED-PACKS-R109.10
Provider: medulla MEDULLA-TYPED-PACKS-R109.11
Consumer: arbora ARBORA-OPS-R861.11
Consumer: arbora ARBORA-OPS-R861.12
Consumer: arbora ARBORA-OPS-R861.16

## Wire shape

The engine stores one class for an app with its revisions and grants (`MEDULLA-TYPED-PACKS-R109.13`), moves an app and a version only along its declared table (`MEDULLA-TYPED-PACKS-R109.10`) and keeps own records of an app as typed records of the graph (`MEDULLA-TYPED-PACKS-R109.11`).

## Refusal codes

- `TRANSITION_REFUSED` for a move that the table does not declare.
- A read without a right answers as for an absent record.

## Authoritative types

- The stored classes of the engine.

## Test vectors

- `tests/api/test_apps_served.py` (planned).
