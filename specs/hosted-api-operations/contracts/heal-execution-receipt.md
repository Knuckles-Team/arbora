# Seam: heal execution approval receipt

Provider: medulla MEDULLA-DECISION-ENGINE-R704.8
Consumer: arbora ARBORA-OPS-R070.1
Consumer: arbora ARBORA-OPS-R070.2

## Wire shape

A destructive step of a tested playbook, and any destructive host operation (`ARBORA-OPS-R070.2`), executes only with a per-run confirmation receipt. The host serves one confirmation-receipt operation per proposed write (`ARBORA-OPS-R070.1`, the generalisation of `ARBORA-OPS-R070`'s `order.proposal.confirm`): the receipt digest binds the proposal, the operation and the approving principal in the R070 64-hex SHA-256 shape. `MEDULLA-DECISION-ENGINE-R704.8` reads the receipt state at the execution boundary: with a receipt the step executes; without one the step stays a proposal. The order path keeps its own operation unchanged; arbora never executes a write without a receipt.

## Refusal codes

`APPROVAL_REQUIRED` when the write has no receipt; `PLAN_STALE` for a stale proposal (the existing `OpError` code). The engine-side untested-playbook code stays `MEDULLA-DECISION-ENGINE-R704.4`'s.

## Authoritative types

The receipt is the host's confirmation record (`ARBORA-OPS-R070`'s digest shape); the playbook and its test binding are `MEDULLA-DECISION-ENGINE-R704.1` and `MEDULLA-DECISION-ENGINE-R704.7`.

## Test vectors

`tests/api/test_generic_approval_receipt.py::test_a_proposed_heal_executes_only_with_a_receipt` proves the seam; the order path proves its receipt in `tests/api/test_order_confirmation.py`.
