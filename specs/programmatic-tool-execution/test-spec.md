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
| T-007 | `ARBORA-PTE-R007` | Contract | The code-mode benchmark (`tests/test_execution_run_benchmark.py`); one stubbed door answering a fixed latency per served call; a program of four tool calls; the sequential side enters through the production client invoke path. | Code mode answers the door exactly once, sequential mode four times; the round-trip ratio equals the program's tool count; the code-mode wall time is below the sequential wall time. Known-bad: a fan-out driver making one door call per tool refuses the comparison; an empty program refuses. The benchmark needs `execution.run` to land for the served verification; it stubs the door only and never production code. |  |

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

- Focused tests: `uv run pytest tests/test_execution_run_operation.py tests/test_execution_run_admission.py tests/test_execution_run_audit.py tests/test_execution_run_budgets.py tests/test_execution_run_effects.py tests/test_execution_run_isolation.py` (planned). The benchmark proof runs today: `uv run pytest tests/test_execution_run_benchmark.py`.
- Repository gates: `python3 scripts/check_public_specs.py`, `uvx --from pre-commit==4.6.0 pre-commit run --files <paths>` (commit stage), `pre-commit run --hook-stage pre-push`, and the pipelines `spec` group; no suppression, whitelist or ratchet.
- Served proof: one composed run of two admitted read tools over MCP `act` and HTTP `POST /api/v1/execution/run` against a deployed runtime, with the per-call audit records and the run identifiers verified; completed acceptance requires this probe against landed code.
