# Seam: heal execution approval receipt

The medulla side of the seam is `decision-engine/contracts/arbora-heal-execution-receipt.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-ORCH-VOCAB-R821.4
Provider: medulla MEDULLA-ORCH-VOCAB-R821.6
Provider: arbora ARBORA-OPS-R070.9
Consumer: arbora ARBORA-OPS-R070.8
Consumer: medulla MEDULLA-DECISION-ENGINE-R704.8

## Wire shape

A heal step that needs an approval runs only on its own governed action. The engine reads the action in its own store, and arbora sends `begin` before the connector call. `receipt.get` is a view for people and clients, and the engine does not call it. The class of a step comes from the served operation, never from the playbook, and an operation with no declared effect counts as irreversible.

- `ARBORA-OPS-R070.8`: `receipt.get` (verb ask, effect READ, scope `approvals:read`) takes `{action_id}` and answers `ReceiptView`. Wire change: yes (one operation).
- `ARBORA-OPS-R070.9`: operation `operations.effects.get` (verb ask, effect READ, scope `kg:read`). Wire change: yes (one operation).

## Refusal codes

- `APPROVAL_REQUIRED`: the step has no approved action for this run.
- `SCOPE_REQUIRED` and `ENGINE_UNAVAILABLE`: `receipt.get` has no read scope, or the engine read failed.
- `INVALID_ARGUMENT`: `action_id` is empty or over 128 characters, or `operation_ids` is empty, longer than 200 entries or holds an entry over 128 characters.

The engine-side untested-playbook code stays that of `MEDULLA-DECISION-ENGINE-R704.4`.

## Authoritative types

- The playbook and its test binding are `MEDULLA-DECISION-ENGINE-R704.1` and `MEDULLA-DECISION-ENGINE-R704.6`.
- `ARBORA-OPS-R070.8`: `ReceiptView` and `ReceiptApproval` in `arbora/api/ops/receipts.py`; the action is `MEDULLA-ORCH-VOCAB-R821.4`.
- `ARBORA-OPS-R070.9`: `OpSpec.heal_effect: Literal["recoverable","irreversible"] = "irreversible"`; `EffectsParams` (`operation_ids: list[str]`); answer `{effects: dict[str, Literal["recoverable","irreversible"]]}`.

## Test vectors

- `tests/api/test_heal_governed_served.py::test_a_heal_runs_only_after_approval_of_the_same_digest_and_only_once`.
- `tests/api/test_receipt_ops_served.py::test_the_receipt_is_a_view_of_the_action_and_one_run_never_shows_another`.
- `tests/api/test_operation_effects.py::test_an_undeclared_operation_is_irreversible_and_a_declared_restart_is_recoverable`.
