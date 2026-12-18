# Governed robot actuation

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `robotics-modalities/contracts/governed-robot-actuation.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: arbora ARBORA-OPS-R994
Consumer: medulla MEDULLA-ROBOTICS-MODALITIES-R022
Consumer: scion-sdk SCION-GOVERNED-WRITEBACK-R009

## Wire shape

- `ARBORA-OPS-R994`: operation `actuation.apply` (verb act, effect WRITE, `Confirm.PLAN`, `Idempotency.KEY_REQUIRED`, `AuditClass.IDENTITY_CHAIN`); proposal and receipt are the seam shapes. Wire change: yes (one operation).

## Refusal codes

- `ACTUATION_APPROVAL_REQUIRED`: the plan has no approval by a distinct approver.
- `ACTUATION_DIGEST_MISMATCH`: the approved digest differs from the proposal digest.
- `ACTUATION_ENVELOPE_BREACH`: a step of the sequence leaves the envelope.
- `ACTUATION_ESTOP_ENGAGED`: the emergency stop is engaged for the robot.
- `ACTUATION_PROPOSAL_STALE`: the proposal is older than its maximum age or the model artifact is revoked.
- `ACTUATION_NOT_SIMULATED`: the world-model simulation did not run or did not pass.

## Authoritative types

- `ARBORA-OPS-R994`: `ActionProposal` (frozen: `proposal_id`, `rollout_id`, `action_digest`, `action_blob_ref`, `envelope: Envelope`, `predicted_ref`, `source_step`, `model_digest`, `max_age_ms: int`); `Envelope` (`axis_bounds: dict[str, tuple[float, float]]`, `max_rate: float`, `workspace: dict[str, tuple[float, float]]`, `max_duration_ms: int`); `ActuationReceipt` (`proposal_id`, `action_digest`, `approver`, `decision_digest`, `status`, `interval_ms: tuple[int, int]`, `observed_refs: tuple[str, ...]`, `breaches: tuple[str, ...]`).

## Test vectors

- `tests/api/test_actuation_served.py::test_an_approved_proposal_is_checked_simulated_applied_once_and_uncertain_is_never_applied`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
