# Seam: heal execution approval receipt

The medulla side of the seam is `decision-engine/contracts/arbora-heal-execution-receipt.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-DECISION-ENGINE-R704.4
Provider: arbora ARBORA-OPS-R070.8
Provider: arbora ARBORA-OPS-R070.9
Consumer: arbora ARBORA-OPS-R070.1
Consumer: arbora ARBORA-OPS-R070.2
Consumer: medulla MEDULLA-DECISION-ENGINE-R704.8

## Wire shape

An irreversible step (delete, prune, wipe, remove data or volumes, revoke, overwrite without a backup, or anything that moves money) always executes only with a per-run confirmation receipt, and an operation with no declared effect counts as irreversible (`ARBORA-OPS-R070.2`). A recoverable-disruption step (restart, stop and start, reboot, scale, reload, reopen a tunnel) needs none inside an `AutoRunnable` playbook whose approval names that operation, the target scope and a run limit, and needs a receipt outside one. The class comes from the served operation, never from the playbook. The receipt digest binds the proposal, the operation and the approving principal in the `ARBORA-OPS-R070` 64-hex SHA-256 shape (`ARBORA-OPS-R070.1`). The engine reads the receipt state at the execution boundary: with a receipt, or inside the approved bounds, the step executes; otherwise it stays a proposal. The order path keeps its own operation.

- `ARBORA-OPS-R070.8`: `receipt.confirm` (verb act, effect WRITE, `Confirm.PLAN`, `Idempotency.KEY_REQUIRED`, `AuditClass.IDENTITY_CHAIN`) answers `ConfirmationReceipt`; `receipt.get` (verb ask, effect READ) answers `{state, receipt?}`. Wire change: yes (two operations).
- `ARBORA-OPS-R070.9`: operation `operations.effects.get` (verb ask, effect READ, scope `kg:read`). Wire change: yes (one operation).

## Refusal codes

- `APPROVAL_REQUIRED`: the write has no receipt.
- `PLAN_STALE`: the proposal is stale.
- `RECEIPT_NOT_FOUND`: `receipt.get` or a spend names no receipt for the tuple in the caller tenant.
- `PLAN_MISMATCH`: the confirmed `params_digest` differs from the digest of the stored plan.
- `SELF_APPROVAL`: the confirming principal is the proposer or its delegate.
- `PLAN_EXPIRED`: the plan lease lapsed before the confirmation.
- `INVALID_ARGUMENT`: `operation_ids` is empty, longer than 200 entries or holds an entry over 128 characters.

The engine-side untested-playbook code stays that of `MEDULLA-DECISION-ENGINE-R704.4`.

## Authoritative types

- The playbook and its test binding are `MEDULLA-DECISION-ENGINE-R704.1` and `MEDULLA-DECISION-ENGINE-R704.6`.
- `ARBORA-OPS-R070.8`: `ConfirmationReceipt` (frozen: `receipt_id: str`, `operation: str`, `params_digest: str`, `run_id: str`, `step_id: str`, `approver: str`, `decided_at_ms: int`, `state: Literal["issued","spent","expired"]`); `ConfirmParams` (`operation`, `params_digest`, `run_id`, `step_id`); `GetParams` (same four fields).
- `ARBORA-OPS-R070.9`: `OpSpec.heal_effect: Literal["recoverable","irreversible"] = "irreversible"`; `EffectsParams` (`operation_ids: list[str]`); answer `{effects: dict[str, Literal["recoverable","irreversible"]]}`.

## Test vectors

- `tests/api/test_generic_approval_receipt.py::test_a_proposed_heal_executes_only_with_a_receipt` proves the seam; the order path proves its receipt in `tests/api/test_order_confirmation.py`.
- `tests/api/test_receipt_ops_served.py::test_confirm_binds_the_tuple_and_a_receipt_is_spent_once_and_never_covers_another_run`.
- `tests/api/test_operation_effects.py::test_an_undeclared_operation_is_irreversible_and_a_declared_restart_is_recoverable`.
