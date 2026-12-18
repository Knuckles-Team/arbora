# Governed robot actuation

Seam between the engine's action proposal, the served approval and apply path, and the connector SDK's actuation port.

Provider: medulla MEDULLA-ROBOTICS-MODALITIES-R016
Provider: scion-sdk SCION-GOVERNED-WRITEBACK-R009
Consumer: arbora ARBORA-OPS-R994.1

## Wire shape

- Proposal (engine): proposal id, action digest (SHA-256 of the canonical action sequence and envelope), action tensor by blob reference, envelope (per-axis bounds, maximum rate, workspace limits, maximum duration), predicted outcome by reference, source step, model artifact digest and maximum age.
- Apply (door to port): the proposal id, the digest, the approval receipt id, the envelope and the idempotency key `actuate:<digest>`.
- Receipt (port to door to engine): proposal id, action digest, approval identity and decision digest, effect status (applied, partial, refused, uncertain, aborted), the interval applied, the observed steps by reference and the envelope breaches.

## Refusal codes

- Door: `ACTUATION_APPROVAL_REQUIRED`, `ACTUATION_DIGEST_MISMATCH`, `ACTUATION_NOT_SIMULATED`, `ACTUATION_PROPOSAL_STALE`, `ACTUATION_ENVELOPE_BREACH`, `ACTUATION_ESTOP_ENGAGED`, `ACTUATION_TRANSITION_ILLEGAL`, `ACTUATION_RELEASE_QUORUM`.
- Port: `ACTUATION_PORT_UNAVAILABLE`, `ACTUATION_OUTCOME_UNCERTAIN`.
- Engine: `PROPOSAL_ENVELOPE_MISSING`, `PROPOSAL_DIGEST_MISMATCH`, `PROPOSAL_STALE_STATE`, `PROPOSAL_RECEIPT_UNMATCHED`.

## Authoritative types

- `arbora/api/ops/robot_actuation.py` and `arbora/api/ops/ports.py` (planned by R994.1).
- The actuation port of the connector SDK (planned by SCION-GOVERNED-WRITEBACK-R009).
- The `ActionProposal` class of the engine's robotics vocabulary.

## Test vectors

`tests/api/test_robot_actuation_ops.py::test_apply_runs_once_and_returns_the_receipt` and `tests/api/test_robot_actuation_hot_path.py::test_every_refusal_case_calls_the_port_zero_times` (planned); the shared fixture holds one approved proposal with its receipt, one stale proposal and one uncertain receipt.
