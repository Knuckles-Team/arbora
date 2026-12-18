# Heal execution approval receipt

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `decision-engine/contracts/arbora-heal-execution-receipt.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: arbora ARBORA-OPS-R070.1
Provider: arbora ARBORA-OPS-R070.2
Consumer: medulla MEDULLA-DECISION-ENGINE-R704.8

## Wire shape

- `ARBORA-OPS-R070.1`: `receipt.confirm` (verb act, effect WRITE, `Confirm.PLAN`, `Idempotency.KEY_REQUIRED`, `AuditClass.IDENTITY_CHAIN`) answers `ConfirmationReceipt`; `receipt.get` (verb ask, effect READ) answers `{state, receipt?}`. Wire change: yes (two operations).
- `ARBORA-OPS-R070.2`: operation `operations.effects.get` (verb ask, effect READ, scope `kg:read`). Wire change: yes (one operation).

## Refusal codes

- `RECEIPT_NOT_FOUND`: `receipt.get` or a spend names no receipt for the tuple in the caller tenant.
- `PLAN_MISMATCH`: the confirmed `params_digest` differs from the digest of the stored plan.
- `SELF_APPROVAL`: the confirming principal is the proposer or its delegate.
- `PLAN_EXPIRED`: the plan lease lapsed before the confirmation.
- `INVALID_ARGUMENT`: `operation_ids` is empty, longer than 200 entries or holds an entry over 128 characters.

## Authoritative types

- `ARBORA-OPS-R070.1`: `ConfirmationReceipt` (frozen: `receipt_id: str`, `operation: str`, `params_digest: str`, `run_id: str`, `step_id: str`, `approver: str`, `decided_at_ms: int`, `state: Literal["issued","spent","expired"]`); `ConfirmParams` (`operation`, `params_digest`, `run_id`, `step_id`); `GetParams` (same four fields).
- `ARBORA-OPS-R070.2`: `OpSpec.heal_effect: Literal["recoverable","irreversible"] = "irreversible"`; `EffectsParams` (`operation_ids: list[str]`); answer `{effects: dict[str, Literal["recoverable","irreversible"]]}`.

## Test vectors

- `tests/api/test_receipt_ops_served.py::test_confirm_binds_the_tuple_and_a_receipt_is_spent_once_and_never_covers_another_run`.
- `tests/api/test_operation_effects.py::test_an_undeclared_operation_is_irreversible_and_a_declared_restart_is_recoverable`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
