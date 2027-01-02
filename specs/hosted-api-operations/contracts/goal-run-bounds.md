# Bounds of a goal run

Seam between `ARBORA` and `MEDULLA`. The engine keeps and ends the bounds of a goal run; this file is the arbora side and holds no second definition of the engine behaviour.

Provider: medulla MEDULLA-DECISION-ENGINE-R901.2
Consumer: arbora ARBORA-OPS-R022.2.35

## Wire shape

The goal run operation of the engine takes a bound on the turns and a bound on the spending, and an iteration says which bound ended the run. Wire change: yes (two fields of the run operation and of the iteration).

## Refusal codes

The engine refuses a run without both bounds with `GOAL_INVALID`.

## Authoritative types

- `MEDULLA-DECISION-ENGINE-R901.2`: the goal run operation and the iteration record carry the bound on the turns and the bound on the spending; the engine's types are the authoritative ones.

## Test vectors

- `crates/medulla-source-types/src/agent_goal.rs::tests::a_run_ends_at_its_bound_and_says_which` (planned).
- `tests/api/test_goal_ops.py::test_a_goal_is_run_only_with_bounds` (planned).
