# Seam: Scope registry for share and process operations

Seam between `ARBORA-OPS-R997` in this repository and Medulla. Owner rows: `MEDULLA-IDENTITY-R766` in the medulla repository.

Provider: medulla MEDULLA-IDENTITY-R766
Consumer: arbora ARBORA-OPS-R997
Consumer: arbora ARBORA-IDENTITY-R651

## Wire shape

The engine's scope catalogue decides which scope the share and process methods require. Share methods run under `identity:*`, process compile, import and deploy under `workflow:write` and export under `workflow:read`. `access:ownership` is not a scope.

## Refusal codes

- `SCOPE_REQUIRED`: the caller lacks the scope the operation binds.

## Authoritative types

- Medulla scope catalogue.
- `arbora/api/registry/pending_engine_scopes.yaml`: the pending list.

## Test vectors

- `tests/api/test_pending_engine_scopes.py::test_no_listed_scope_is_in_the_pinned_catalog`.
- `tests/api/test_pending_engine_scopes.py::test_a_share_process_or_ownership_op_refuses_naming_its_medulla_row`.
