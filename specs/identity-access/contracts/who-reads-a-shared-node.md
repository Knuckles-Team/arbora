# Seam: Who reads a shared node

Seam between the share operations of this repository and the engine. The engine decides who reads a node. Arbora shows the words of the engine and decides nothing.

Provider: medulla MEDULLA-IDENTITY-R760.15
Consumer: arbora ARBORA-IDENTITY-R651

## Wire shape

`RbacAdmin` takes `ShareGrant` with `node_id`, `scope` and `grantees`, and `ShareRevoke` with `node_id`. With named grantees only they and the owner read the node. The grant answers in words who reads the node, and arbora passes these words on unchanged.

## Refusal codes

- `ACCESS_DENIED`: the caller may not share the node.
- `AUTH_TENANT_MISMATCH`: the node belongs to another tenant.
- `INVALID_ARGUMENT`: a scope or a grantee has a wrong form.

## Authoritative types

- The share operations of the engine contract.
- `arbora/api/ops/access.py`: `ShareParams` and `ShareRevokeParams`.

## Test vectors

- `tests/api/test_access_ops.py::test_share_grant_and_revoke_reach_engine` and `::test_a_share_says_who_reads_the_node`.
