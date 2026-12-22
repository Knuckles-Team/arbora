# Workstream spend ceiling

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `durable-graph-kernel/contracts/spend-ceiling.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-DURABLE-KERNEL-R867.1
Provider: medulla MEDULLA-DURABLE-KERNEL-R867.1.2
Provider: medulla MEDULLA-DURABLE-KERNEL-R867.1.3
Provider: medulla MEDULLA-DURABLE-KERNEL-R867.1.4
Provider: meristem MERISTEM-HARNESS-CYCLE-R105.1
Provider: meristem MERISTEM-HARNESS-CYCLE-R105.2
Consumer: arbora ARBORA-HOST-R031.2
Consumer: arbora ARBORA-HOST-R031.4

## Wire shape

- `ARBORA-HOST-R031.2`: engine call `AcquireCapacity {cell_id, amount, priority, holder, idempotency_key}` and the metadata key `spend_lease_id`; `agents.plan_run` gains the optional integer param `token_ceiling`. Wire change: yes (one additive optional param).
- `ARBORA-HOST-R031.4`: `CommitWorkItemResult.run_completion.usage` with the counts the harness measured; an unknown count is left out and never 0, and the engine charges the full reservation for it. Wire change: no.

## Refusal codes

- `SPEND_CAP_EXCEEDED`: the engine denied the reservation because the cell remaining capacity is below the requested ceiling.
- `SPEND_CELL_UNSET`: the engine reports a settle or read that names a spend cell it does not hold.
- `PRIORITY_NOT_ALLOWED_FOR_RESOURCE`: the engine refused the priority sent for a spend cell.

## Authoritative types

- `ARBORA-HOST-R031.2`: `EngineRunCapacity.reserve_spend(context, workstream_key: str, run_id: str, tokens: int) -> SpendLease` and `SpendLease` (frozen: `lease_id: str`, `fence: int`, `cell_id: str`, `tokens: int`); `plan_run` params gain `token_ceiling: int | None`.
- `ARBORA-HOST-R031.4`: `completion_usage(block: Mapping[str, Any] | None) -> dict[str, int] | None`.

## Test vectors

- `tests/api/test_run_capacity_served.py::test_plan_run_reserves_spend_writes_the_lease_id_and_refuses_over_the_cap`.
- `tests/api/test_run_capacity_served.py::test_every_terminal_commit_carries_the_measured_usage_or_leaves_it_out`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
