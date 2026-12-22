# Exclusive checkout lease

Seam between `ARBORA` and the repositories named below. The medulla side of the seam is `placement-and-worker-policy/contracts/worktree-lease.md` in the medulla repository; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-PLACEMENT-R786.10
Provider: medulla MEDULLA-PLACEMENT-R786.12
Consumer: arbora ARBORA-HOST-R031.3

## Wire shape

- `ARBORA-HOST-R031.3`: engine call `AcquireCapacity` and `ReleaseCapacity`; denial `exhausted` with `available[0].holders` and a message starting `CAPACITY_CHECKOUT_HELD`. Wire change: no.

## Refusal codes

- `CAPACITY_CHECKOUT_HELD`: the engine denied the acquire because another lease holds the one slot of the checkout cell.

A late release is no refusal: the engine answers the decision `stale_fence` (the fence is not the current one) or `expired` (the lease was reclaimed), and arbora logs it.

## Authoritative types

- `ARBORA-HOST-R031.3`: `checkout_key(host, path) -> str` (64 lowercase hex); `EngineRunCapacity.reserve_checkout(context, run_id, host, path) -> CheckoutLease` (frozen: `lease_id`, `fence`, `cell_id`); `CheckoutHeld` error carrying `holders: list[str]` (at most 8 work item ids).

## Test vectors

- `tests/api/test_run_capacity_served.py::test_a_second_writer_in_one_checkout_is_refused_naming_the_holder`.
- The provider tests named in the medulla contract are the shared vectors; each side proves its calls against the same requests and refusal codes.
