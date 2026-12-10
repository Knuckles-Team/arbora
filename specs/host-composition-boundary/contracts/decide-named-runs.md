# Seam: a named run's plan is the engine's decision

Provider: medulla MEDULLA-DECISION-ENGINE-R903
Consumer: arbora ARBORA-HOST-R044
Provider: arbora ARBORA-HOST-R044
Consumer: meristem MERISTEM-RUN-R019

## Wire shape

The host asks `Decide` with question `RunPlan` and `RunPlanQuestion{plan_name, agent, allowed_tools}`. The engine answers `RunPlanAnswer{plan_name, revision, instructions, tool_names, model_id, max_steps}` from its run plan entries. The host applies the answer unchanged as the run's plan and records `revision` on the run.

## Authoritative types

- `RunPlanQuestion` and `RunPlanAnswer`: medulla's decision-engine types for the `RunPlan` question (`MEDULLA-DECISION-ENGINE-R903`).
- `RunPlan`: meristem's run plan, which the host builds from the answer and `resolve_plan` applies unchanged (`MERISTEM-RUN-R019`).

## Test vectors

- The engine answers `talk-to-the-planet` with instructions `I` and tool names `[a, b]`: the run plan carries `I` and `[a, b]` unchanged.
- The engine refuses `no-such-plan` with `RUN_PLAN_UNKNOWN`: the run fails with that code and no default plan runs.
- A request without `metadata["run_plan"]`: the host sends no `RunPlan` question and runs the default plan.

## Refusal codes

- `RUN_PLAN_UNKNOWN`: the engine holds no plan of that name. The host fails the named run with this code and never substitutes the default plan.
