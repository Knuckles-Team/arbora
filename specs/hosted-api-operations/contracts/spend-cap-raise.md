# Raising a workstream spend cap after a human decision

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `durable-graph-kernel/contracts/spend-ceiling.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-DURABLE-KERNEL-R867.1
Provider: medulla MEDULLA-DURABLE-KERNEL-R867.1.4
Consumer: arbora ARBORA-OPS-R918.11

## Wire shape

- `ARBORA-OPS-R918.11`: operation `spend.cap.raise` (verb manage, effect WRITE, `Confirm.PLAN`, scope `capacity:admin` for the executing call, `Idempotency.KEY_REQUIRED`, `AuditClass.EVENT`) forwarding `UpdateCapacityCell`. Wire change: yes (one operation).

## Refusal codes

- `SPEND_CELL_UNSET`: the engine holds no spend cell for the workstream key.
- `SELF_APPROVAL`: the approving principal is the proposer or its delegate.
- `PLAN_EXPIRED`: the plan lease lapsed before the decision.

## Authoritative types

- `ARBORA-OPS-R918.11`: `SpendCapRaiseParams` (`workstream_key: str`, `new_capacity_tokens: int`, `reason: str`); answer `{cell_id: str, capacity: int, verdict: str}`.

## Test vectors

- `tests/api/test_spend_cap_raise_served.py::test_a_cap_is_raised_only_after_a_distinct_approver_and_changes_nothing_on_denial`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
