# Seam: Recorded ownership fact

Seam between `ARBORA-IDENTITY-R654` in this repository and Medulla. Owner rows: `MEDULLA-IDENTITY-R765` in the medulla repository.

Provider: medulla MEDULLA-IDENTITY-R765
Provider: medulla MEDULLA-IDENTITY-R700.3
Consumer: arbora ARBORA-IDENTITY-R654

## Wire shape

Ownership is a recorded registry fact of the engine. The earlier ownership plan and apply scope, `MEDULLA-IDENTITY-R700.3`, is retired and no `access:ownership` scope exists. The operations read and change the fact under `identity:admin`, or they refuse `UNAVAILABLE` naming the method.

## Refusal codes

- `UNAVAILABLE`: the engine refuses the method; the refusal names it until the rewrite lands.

## Authoritative types

- Medulla ownership registry fact.
- `arbora/api/ops/access_service.py`: `plan_ownership` and `apply_ownership`.

## Test vectors

- `tests/api/test_pending_engine_scopes.py::test_a_share_process_or_ownership_op_refuses_naming_its_medulla_row`.
