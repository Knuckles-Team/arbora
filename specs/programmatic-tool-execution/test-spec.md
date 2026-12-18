# ARBORA-PTE — Test specification

Governing spec: [spec.md](spec.md).

Every assertion runs against the landed code and reports a pass/fail result. Each row test binds its row through the repository's spec-mark convention. A source test is not served acceptance; the served proof below runs against a deployed runtime.

| Test ID | Requirement | Level | Setup and input | Expected observation | Evidence |
|---|---|---|---|---|---|
| T-001 | `ARBORA-PTE-R001` | Contract/integration | The operation module registered in the factory tuple (`tests/test_execution_run_operation.py`, planned); one caller with two admitted read tools; program text composing both. | The operation registers, lists by discovery, answers over MCP and HTTP; one composed run returns the composed value, logs, per-call records and run identifiers. |  |
| T-002 | `ARBORA-PTE-R002` | Contract | The admitted-set projection (`tests/test_execution_run_admission.py`, planned); a requested subset naming one admitted and one outside tool. | The intersection exposes the admitted tool only; the outside name refuses UNKNOWN_TOOL and never executes; no registration entry point exists. |  |
| T-003 | `ARBORA-PTE-R003` | Integration | A two-call program through the fleet gateway (`tests/test_execution_run_audit.py`, planned); item authority revoked between the two calls. | Each call yields one record with caller, operation, argument digest, result digest and timing under the run trace; the revoked call refuses at call time; no record carries program text or argument values. |  |
| T-004 | `ARBORA-PTE-R004` | Integration | Budgets at their defaults (`tests/test_execution_run_budgets.py`, planned); one run over its wall clock, one over its memory limit, one with a never-settling call. | Expiry terminates, settles every in-flight call and reaps the worker; the memory kill reports distinctly from the timeout; the hung call settles at chain end. |  |
| T-005 | `ARBORA-PTE-R005` | Integration | A destructive-effect item and a write-effect item in the admitted set (`tests/test_execution_run_effects.py`, planned). | The destructive call refuses with a typed refusal naming the item and no effect occurs; the write call follows the direct-call rules and its capacity partition; a plan confirmation cannot be manufactured. |  |
| T-006 | `ARBORA-PTE-R006` | Contract/integration | The worker environment probe (`tests/test_execution_run_isolation.py`, planned); program text attempting filesystem, network and credential access; a run with the runtime missing. | Each access attempt fails; only the validated stdout channel carries calls; secrets never appear to program text; the missing runtime refuses UNAVAILABLE with no degraded path. |  |

## Negative and boundary cases

- A requested tool name outside the admitted set refuses UNKNOWN_TOOL every time; nothing is silently dropped and nothing is added.
- An unavailable authorization policy at invoke time refuses the run and spawns nothing.
- A registry generation change between admission and a call refuses the call at call time.
- A bridged call that never settles is settled at chain end, and the worker is reaped in `finally`.
- Output above the cap truncates host-side at the cap and records the truncation.
- A caller raising a budget above its tenant or policy ceiling refuses; a caller lowering a budget succeeds.
- Program text attempting to register, load or unload a tool fails as unknown program content; no registration surface exists.
- The same idempotency key presented twice answers through the existing envelope rule for write operations.

## Quality and release proof

- Focused tests: `uv run pytest tests/test_execution_run_operation.py tests/test_execution_run_admission.py tests/test_execution_run_audit.py tests/test_execution_run_budgets.py tests/test_execution_run_effects.py tests/test_execution_run_isolation.py` (planned).
- Repository gates: `python3 scripts/check_public_specs.py`, `uvx --from pre-commit==4.6.0 pre-commit run --files <paths>` (commit stage), `pre-commit run --hook-stage pre-push`, and the pipelines `spec` group; no suppression, whitelist or ratchet.
- Served proof: one composed run of two admitted read tools over MCP `act` and HTTP `POST /api/v1/execution/run` against a deployed runtime, with the per-call audit records and the run identifiers verified; completed acceptance requires this probe against landed code.

## Failure modes

| Row | Invalid input | Missing dependency | Concurrency or race | Partial failure | Retry and idempotency | Timeout or limit | Authz boundary | Upgrade, migration, rollback |
|---|---|---|---|---|---|---|---|---|
| `ARBORA-PTE-R001` | ARBORA-PTE-R001 (the invoke pipeline validates params before the handler). | ARBORA-PTE-R006 (a missing worker runtime refuses with no degraded path). | n/a: each run owns its worker and its in-flight call table. | ARBORA-PTE-R004 (an expired run settles every in-flight call). | ARBORA-PTE-R001 (the idempotency key follows the write envelope rule). | ARBORA-PTE-R004 (the default wall clock is 30 seconds). | ARBORA-PTE-R002 (only admitted tools are exposed). | n/a: the run is ephemeral and stores nothing. |
| `ARBORA-PTE-R002` | ARBORA-PTE-R002 (a name outside the admitted set refuses UNKNOWN_TOOL). | ARBORA-PTE-R002 (an unavailable authorization policy refuses and spawns nothing). | ARBORA-PTE-R003 (a registry change between admission and a call refuses at call time). | n/a: admission runs before spawn and writes nothing. | n/a: admission is computed fresh at each invoke. | n/a: admission is one in-process projection read. | ARBORA-PTE-R002 (program text cannot widen the exposed set). | n/a: admission is computed per run and stores nothing. |
| `ARBORA-PTE-R003` | ARBORA-PTE-R002 (a call to a name outside the exposed set refuses). | ARBORA-PTE-R003 (an unbound fleet gateway refuses the call). | ARBORA-PTE-R003 (authority revoked between two calls refuses the second). | ARBORA-PTE-R003 (a refused call settles and the program continues or ends). | n/a: each call is one gateway decision and replay waits for durable receipts. | ARBORA-PTE-R004 (the call cap and the wall clock bound the calls). | ARBORA-PTE-R003 (each call rechecks item authority). | n/a: records use the existing trace writer shape. |
| `ARBORA-PTE-R004` | ARBORA-PTE-R004 (a budget above the ceiling refuses). | ARBORA-PTE-R006 (a missing worker runtime refuses). | ARBORA-PTE-R004 (a never-settling call settles at chain end). | ARBORA-PTE-R004 (expiry settles in-flight calls before the reap). | n/a: the run keeps no durable state to resume. | ARBORA-PTE-R004 (30 seconds, 64 calls, 200000 characters and 128 MB by default). | ARBORA-PTE-R004 (a caller may lower but never raise its ceiling). | n/a: budgets are per-run values with no stored form. |
| `ARBORA-PTE-R005` | ARBORA-PTE-R005 (a destructive item refuses by name). | ARBORA-PTE-R003 (an unbound gateway refuses the call). | ARBORA-PTE-R003 (authority is rechecked at call time). | ARBORA-PTE-R005 (a destructive refusal performs no effect). | n/a: a program cannot make a plan confirmation, so no confirmed replay exists. | ARBORA-PTE-R004 (budgets bound every call). | ARBORA-PTE-R005 (a program performs no effect the caller could not perform directly). | n/a: the row reuses the fleet effect classification. |
| `ARBORA-PTE-R006` | ARBORA-PTE-R006 (the host refuses a message off schema on standard output). | ARBORA-PTE-R006 (a missing runtime refuses with no degraded path). | n/a: one dedicated process per run. | ARBORA-PTE-R004 (the worker is reaped on every exit path). | n/a: the run is ephemeral. | ARBORA-PTE-R004 (the supervisor kills the worker at the wall clock). | ARBORA-PTE-R006 (secrets stay host-side and never reach program text). | n/a: the worker contract is runtime-agnostic and stores nothing. |
