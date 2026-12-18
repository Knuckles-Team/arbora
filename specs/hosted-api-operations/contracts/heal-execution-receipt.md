# Seam: heal execution approval receipt

Provider: medulla MEDULLA-DECISION-ENGINE-R704.4 (the playbook family is evaluate-only; the executor and its receipt spend are arbora's, no engine row serves heal execution)
Consumer: arbora ARBORA-OPS-R070.1
Consumer: arbora ARBORA-OPS-R070.2

## Wire shape

An irreversible step (delete, prune, wipe, remove data or volumes, revoke, overwrite without a backup, or anything that moves money) always executes only with a per-run confirmation receipt, and an operation with no declared effect counts as irreversible (`ARBORA-OPS-R070.2`). A recoverable-disruption step (restart, stop and start, reboot, scale, reload, reopen a tunnel) needs none inside an `AutoRunnable` playbook whose approval names that operation, the target scope and a run limit, and needs a receipt outside one. The class comes from the served operation, never from the playbook. The host serves one confirmation-receipt operation per proposed write (`ARBORA-OPS-R070.1`, the generalisation of `ARBORA-OPS-R070`'s `order.proposal.confirm`): the receipt digest binds the proposal, the operation and the approving principal in the R070 64-hex SHA-256 shape. `MEDULLA-DECISION-ENGINE-R704` reads the receipt state at the execution boundary: with a receipt, or inside the approved bounds, the step executes; otherwise it stays a proposal. The order path keeps its own operation unchanged; arbora never executes an irreversible write without a receipt.

## Refusal codes

`APPROVAL_REQUIRED` when the write has no receipt; `PLAN_STALE` for a stale proposal (the existing `OpError` code). The engine-side untested-playbook code stays `MEDULLA-DECISION-ENGINE-R704.4`'s.

## Authoritative types

The receipt is the host's confirmation record (`ARBORA-OPS-R070`'s digest shape); the playbook and its test binding are `MEDULLA-DECISION-ENGINE-R704.1` and `MEDULLA-DECISION-ENGINE-R704.6`.

## Test vectors

`tests/api/test_generic_approval_receipt.py::test_a_proposed_heal_executes_only_with_a_receipt` proves the seam; the order path proves its receipt in `tests/api/test_order_confirmation.py`.
