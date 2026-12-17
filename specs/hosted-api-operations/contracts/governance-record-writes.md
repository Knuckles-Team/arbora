# Governance record writes

Seam between `ARBORA-OPS` and Medulla. Owner rows: `MEDULLA-IDENTITY-R760.8` in the medulla repository, and `ARBORA-OPS-R070` and `ARBORA-OPS-R918.10` in this repository.

Provider: medulla MEDULLA-IDENTITY-R760.8
Consumer: arbora ARBORA-OPS-R918.10

## Wire shape

An approval receipt, order confirmation, re-authentication, spent mark, rule seed marker, approval rule or playbook run is a graph node of a closed list of kinds, recognised by its label (a plain name or the local name of an IRI, in any case) or by its node id prefix. The engine commits a write of one, or of an edge touching one, only for a caller registered as its `System` identity. Arbora writes them as its own process identity after its own role check, and reads them unchanged.

## Refusal codes

- `POLICY_DENIED`: the writer is not the System identity; the refusal names the kind and the node id, and nothing is written.

Arbora checks at process start that the engine holds its process principal as System, and refuses to start otherwise.

## Authoritative types

- Medulla `GOVERNANCE_RECORD_KINDS` and `AgentRole::System`.
- `arbora/api/ops/engine_calls.py`: `engine_send_as_process`.
- `arbora/mcp_server/process_identity.py`: `process_identity_startup`.

## Test vectors

- `tests/api/test_governance_writes_by_process.py::test_an_operator_sets_a_rule_and_the_write_is_the_process_identitys`.
- `tests/mcp_server/test_process_identity_startup.py::test_any_other_process_identity_refuses_at_start_naming_the_fix`.
