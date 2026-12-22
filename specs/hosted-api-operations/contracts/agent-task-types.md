# Agent task types

Seam between the arbora task operations and the clients that call them. Arbora owns the envelope and publishes closed schemas in its live OpenAPI document. Clients use the TypeScript types that scion-sdk generates from those schemas; no client writes its own copy.

Provider: arbora ARBORA-OPS-R989.3
Provider: arbora ARBORA-OPS-R989
Provider: arbora ARBORA-OPS-R989.1
Provider: arbora ARBORA-OPS-R989.2
Consumer: understory UNDERSTORY-DOOR-R001.2
Consumer: understory UNDERSTORY-SURFACES-R002
Consumer: understory UNDERSTORY-SURFACES-R003

## Wire shape

- `agents.tasks.list` params `TaskListParams {cursor?: string (<= 1024), limit?: integer 1..100 = 50}`; result `TaskListResult {value: TaskPage {items: TaskRecord[], next_cursor: string | null}}`.
- `agents.tasks.get` params `TaskRefParams {task_id: string (1..80)}`; result `TaskResult {value: TaskRecord}`.
- `agents.tasks.cancel` params `TaskRefParams`; result `TaskResult {value: TaskRecord}`. Send an `Idempotency-Key`; a repeated cancel answers the same record.
- `TaskRecord {task_id: string, agent_id: string | null, state: "queued" | "pending_approval" | "active" | "done" | "failed", step: integer >= 0, updated_at_ms: integer | null, error_code: string | null, run_id: string | null}`. `run_id` (1 to 512 characters) names the run for `runs.get`, `runs.current_plan` and `runs.execution_graph`. It equals the task id when no separate run id is stored, and it is set before the run starts: read `state` to see whether the task runs. When it differs from the task id, `runs.get` and `runs.events` need `task_id` too. It is null only for a task that carries no run id at all. A cancelled task is `state: "failed"` with `error_code: "CANCELED"`.
- Every schema is closed (`additionalProperties: false`). The OpenAPI component names equal the model names above.
- The success and refusal envelopes are the served operation envelopes of `ARBORA-OPS-R025`.

## Refusal codes

- `SCOPE_REQUIRED`: the caller lacks `kg:read` (list, get) or `kg:write` (cancel).
- `INVALID_ARGUMENT`: a param breaks its bound, or the cursor was not issued by the task store.
- `NOT_FOUND`: the task does not exist or belongs to another principal; both answer the same detail.
- `UNAVAILABLE`: no A2A authority is composed.

## Authoritative types

- `arbora/api/ops/agents.py` (`TaskRecord`, `TaskPage`, `TaskListResult`, `TaskResult`, `TaskListParams`, `TaskRefParams`).
- The served document `GET /api/v1/openapi.json`, built by `arbora/api/http/openapi.py`.
- `src/lib/arbora/client.ts` in understory.

## Test vectors

- `tests/api/test_agent_task_types.py`.
- `tests/client.test.ts` in understory.
