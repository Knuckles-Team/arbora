# Guarded server registrations

Seam between `ARBORA-FLEET` and Medulla. Owner rows: `MEDULLA-IDENTITY-R760.8` in the medulla repository and `ARBORA-FLEET-R101.19` in this repository.

Provider: medulla MEDULLA-IDENTITY-R760.8
Consumer: arbora ARBORA-FLEET-R101.19

## Wire shape

A server registration is a graph node of a kind that the engine guards. The engine commits a write of one only for a caller registered as its `System` identity. Arbora writes the state of a connector without a release record into that node as its own process identity.

## Refusal codes

- `POLICY_DENIED`: the writer is not the System identity, and nothing is written.

## Authoritative types

- Medulla `GOVERNANCE_RECORD_KINDS` and `AgentRole::System`.
- `arbora/fleet/server_registry.py`: `ServerRegistration`.
- `arbora/fleet/connector_takeover.py`: `is_taken_over`.

## Test vectors

- `tests/fleet/test_connector_takeover.py::test_only_a_connector_with_an_old_pack_is_taken_over`.
- `tests/fleet/test_connector_takeover.py::test_no_change_of_a_registration_sets_it`.
