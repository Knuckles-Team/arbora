# Delegated run identity

Seam between `ARBORA-A2A` and Medulla. Owner rows: `MEDULLA-IDENTITY-R742` and `MEDULLA-IDENTITY-R744` in the medulla repository, `ARBORA-A2A-R001.2.2.1` and `ARBORA-A2A-R001.2.2.5` in this repository.

Provider: medulla MEDULLA-IDENTITY-R742
Consumer: arbora ARBORA-A2A-R001.2.2.1

## Wire shape

A run works in a session of its own from its first step. Each engine call of the run names the person. Before each step, arbora's process reads the delegation of the run (`GetDelegationRecord`). The answer holds the record, its standing, whether the person is active, and whether the person still holds every operation of the record. The process holds no scope that lets it act as a person.

The signed claims of each request of a run hold `delegation_id` and, as `scopes`, the operations of the record together with the markings of the person. The engine grants what both the claims and the record name. The record holds `agent`, the name of the agent that runs.

## Refusal codes

- `PERSON_DISABLED`: the person is not active.
- `DELEGATION_REVOKED`: the delegation is unknown, belongs to another run or was withdrawn.
- `DELEGATION_ENDED`: the time of the delegation is over.
- `RIGHT_LOST`: the person no longer holds an operation of the record.
- `DELEGATION_INVALID`: a run names no delegation that can be used. It does not begin.

The run ends `failed` with the reason. Arbora never falls back to acting as the host.

## Authoritative types

- Medulla `DelegationState`.
- `arbora/a2a/run_delegation.py`: `delegation_reason`.
- `arbora/a2a/run_session.py`: `working_session` and `owner_session`.
- `arbora/security/run_carried.py`: the rights that a run may carry.

## Test vectors

- `tests/a2a/test_run_carried_rights.py`.
- `tests/a2a/test_run_own_session.py`.
- `tests/a2a/test_checkpoint_resume_served.py::test_a_run_that_is_taken_up_again_works_as_its_owner_and_never_as_the_host`.
