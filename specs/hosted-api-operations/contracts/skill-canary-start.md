# Skill canary start

Seam between the canary kernels of the engine and the bounded start that arbora serves.

Provider: medulla MEDULLA-DECISION-ENGINE-R712.2
Provider: medulla MEDULLA-DECISION-ENGINE-R712.3
Consumer: arbora ARBORA-OPS-R956.1

## Wire shape

- Arbora sends `Decide` kind `Promotion` with `mode = canary`. The engine answers `ramp`, `hold` or `rollback`.
- Arbora sends `DecisionLog` `learn` with the write `record_canary` and `SkillCanary { skill_ref, champion_revision, challenger_revision, traffic_ppm, window_ms }`. `traffic_ppm` is 50000 to 200000 and `window_ms` is 604800000.
- The champion pointer read returns the running split as `ChampionPointer.canary`. The count of challenger runs is the count of its recorded rollouts.
- The same write takes the split off after `rollback`, after the window and after 200 runs.

## Refusal codes

| Engine code | Arbora code | Meaning |
|---|---|---|
| `CANARY_TRAFFIC_OUT_OF_BOUNDS` | the same | The share is outside the engine limits |
| `CANARY_NO_CHAMPION` | the same | The skill has no published revision to compare with |
| (a running canary) | `CANARY_RUNNING` | The skill has a running canary |

## Authoritative types

- `SkillCanary` in `crates/medulla-decision-policy-types/src/skill_eval.rs`.
- `handle_canary_start` in `arbora/api/ops/skills_eval.py` (planned).

## Test vectors

`tests/api/test_skills_eval_ops.py::test_canary_start_runs_one_bounded_split_and_stops_on_a_worse_result` (planned).
