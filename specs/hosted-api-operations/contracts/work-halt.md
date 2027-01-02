# Seam: work halt

Provider: medulla MEDULLA-DURABLE-KERNEL-R962.1
Provider: medulla MEDULLA-DURABLE-KERNEL-R962.3
Provider: medulla MEDULLA-DURABLE-KERNEL-R962.5
Provider: medulla MEDULLA-DURABLE-KERNEL-R962.6
Consumer: arbora ARBORA-OPS-R022.2.24
Consumer: arbora ARBORA-OPS-R022.2.25
Consumer: arbora ARBORA-OPS-R022.2.26
Consumer: arbora ARBORA-OPS-R022.2.30
Consumer: arbora ARBORA-OPS-R022.2.31
Consumer: arbora ARBORA-OPS-R022.2.32

The engine owns the state and refuses each grant of work. Arbora owns the operations, the check before an outgoing call and the host command.

## Wire shape

- `WorkHaltRaise { scope, reason }` -> `{ record }`. `scope` is `{ kind: "person", person }` or `{ kind: "tenant" }`.
- `WorkHaltGet { scope }` -> `{ record }`. `record` is `{ scope, state, revision, raised_by, raised_via, raised_at_ms, reason }`.
- `WorkHaltHeld { scope, limit, cursor }` -> `{ entries: [{ kind, id, agent, person, since_ms, effect_open }], next_cursor }`.
- `WorkHaltLift { scope, revision, restart: [{ kind, id }] }` -> `{ record }`.
- The outbox topic `work.halt` carries `{ scope, state, revision, changed_by, via, at_ms }`.

## Refusal codes

- `WORK_HALTED` and `WORK_HALT_UNKNOWN` become `AUTONOMY_STOPPED`.
- `WORK_HALT_PERSON_REQUIRED` becomes `POLICY_DENIED`, and `ACCESS_DENIED` becomes `SCOPE_REQUIRED`.
- `REVISION_CONFLICT` stays as it is.

## Authoritative types

`WorkHaltRecord`, `WorkHaltState` and `HeldEntry` of the engine. Arbora generates its client types from the engine contract.

## Test vectors

The served test of `ARBORA-OPS-R022.2.33` runs against a real engine.
