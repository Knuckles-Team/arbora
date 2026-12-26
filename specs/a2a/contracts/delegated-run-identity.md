# Delegated run identity

Seam between `ARBORA-A2A` and Medulla. Owner rows: `MEDULLA-IDENTITY-R742` in the medulla repository and `ARBORA-A2A-R001.2.2.1` in this repository.

Provider: medulla MEDULLA-IDENTITY-R742
Consumer: arbora ARBORA-A2A-R001.2.2.1

## Wire shape

A run works in a session of its own from its first step. Each engine call of the run names the person. Before each step, arbora's process reads the delegation of the run (`GetDelegationRecord`). The answer holds the record, its standing, whether the person is active, and whether the person still holds every operation of the record. The process holds no scope that lets it act as a person.

## Refusal codes

- `PERSON_DISABLED`: the person is not active.
- `DELEGATION_REVOKED`: the delegation is unknown, belongs to another run or was withdrawn.
- `DELEGATION_ENDED`: the time of the delegation is over.
- `RIGHT_LOST`: the person no longer holds an operation of the record.
- `DELEGATION_INVALID`: a run that is taken up again names no delegation that can be used.

The run ends `failed` with the reason. Arbora never falls back to acting as the host.

## Authoritative types

- Medulla `DelegationState`.
- `arbora/a2a/run_delegation.py`: `delegation_reason`.
- `arbora/a2a/run_session.py`: `working_session` and `owner_session`.

## Test vectors

- `tests/a2a/test_run_own_session.py`.
- `tests/a2a/test_checkpoint_resume_served.py::test_a_run_that_is_taken_up_again_works_as_its_owner_and_never_as_the_host`.
