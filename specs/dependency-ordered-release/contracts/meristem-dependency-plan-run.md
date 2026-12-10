# Seam: dependency-plan runs and continuation history

Provider: meristem MERISTEM-RUN-R001.6
Consumer: arbora ARBORA-RELEASE-R003.4.1
Provider: meristem MERISTEM-RUN-R001.6.1
Consumer: arbora ARBORA-RELEASE-R003.4.5
Provider: meristem MERISTEM-RUN-R001.6.4
Consumer: arbora ARBORA-RELEASE-R003.4.8
Provider: meristem MERISTEM-RUN-R001.6.7
Consumer: arbora ARBORA-RELEASE-R003.4.9
Provider: meristem MERISTEM-RUN-R001.9.1
Consumer: arbora ARBORA-RELEASE-R003.4.13

## Wire shape

Arbora admits a task-plan run and builds the harness `DependencyPlan` in `arbora/api/ops/plan_execution.py::run_plan_for`. Each `RunTask` is a prompt step or a tool step `call: {server, tool, arguments}`. An argument is a literal or a `{"$ref": "steps.<task_id>.output.<json.path>"}` binding. Arbora binds the governed `ToolCaller` port. The harness calls it with the server, tool, resolved arguments and task id. The run result carries one record per tool step in declaration order. A record holds the task id, the resolved arguments, the outcome (`ok`, `refused` or `failed`), the result and the elapsed time. For a continuation, Arbora's host provider hands the harness a version-one completed text-message envelope.

## Refusal codes

Arbora refuses before the harness runs: `SCOPE_DENIED`, `CONFIRMATION_REQUIRED` and `STEP_UP_REQUIRED` for tool steps (ARBORA-RELEASE-R003.4.5). A continuation refuses `CONTINUATION_HISTORY_UNSUPPORTED`, `CONTINUATION_LIFECYCLE_INVALID`, `CHILD_OWNER_MISMATCH` or `HISTORY_REVISION_CONFLICT` (ARBORA-RELEASE-R003.4.13). The harness reports a refused or failed tool step in its step record, not as an Arbora code.

## Authoritative types

The harness types `DependencyPlan`, `RunTask`, `ToolStep` and `RunPlanFailure` in meristem `meristem/graph/state.py`. Arbora's plan mapping in `arbora/api/ops/plan_execution.py` and `arbora/api/ops/plans.py`.

## Test vectors

The provider vector is the hot-path proof of `MERISTEM-RUN-R001.6.7` in meristem's `test-spec.md`. The consumer vectors are the bound tests of ARBORA-RELEASE-R003.4.1, R003.4.5, R003.4.8, R003.4.9 and R003.4.13 in this spec's `test-spec.md`.
