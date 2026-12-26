# Seam: the refusal of a delegation

Provider: medulla MEDULLA-IDENTITY-R742.1.1
Consumer: arbora ARBORA-A2A-R001.2.2

## Wire shape

The engine's refusal holds the code and `missing_operations`, a sorted list of at most 64 registered scope names. Arbora puts these names into `missing_scopes` of its own answer and sends no second record with a smaller set. Without the list the answer holds the code alone.

## Refusal codes

- `IDENTITY_DELEGATION_EXCEEDS_GRANTS`: the record names an operation that the roles of the caller do not grant. Arbora answers `SCOPE_REQUIRED` with the names, and `POLICY_DENIED` with this code as its reason when it has no names.

## Authoritative types

- The identity refusal of the engine client, and `arbora/a2a/run_delegation.py`.

## Test vectors

- `tests/a2a/test_agent_run_delegation_served.py`: a refused record is answered with the missing scopes, and one record call is made.
