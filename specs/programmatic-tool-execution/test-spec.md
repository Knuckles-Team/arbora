# ARBORA-PTE — Test specification

Governing spec: [spec.md](spec.md).

Every assertion runs against the landed code and reports a pass/fail result. Each row test binds its row through the repository's spec-mark convention. A source test is not served acceptance; the served proof below runs against a deployed runtime.

| Test ID | Requirement | Level | Setup and input | Expected observation | Evidence |
|---|---|---|---|---|---|
| T-001 | `ARBORA-PTE-R001` | Contract/integration | The operation module registered in the factory tuple (`tests/test_execution_run_operation.py`, planned); one caller with two admitted read tools; program text composing both. | The operation registers, lists by discovery, answers over MCP and HTTP; one composed run returns the composed value, logs, per-call records and run identifiers. |  |
| T-002 | `ARBORA-PTE-R002` | Contract | The admitted-set projection (`tests/test_execution_run_admission.py`, planned); a requested subset naming one admitted and one outside tool. | The intersection exposes the admitted tool only; the outside name refuses UNKNOWN_TOOL and never executes; no registration entry point exists. |  |
| T-003 | `ARBORA-PTE-R003` | Integration | A two-call program through the real invoke pipeline (`tests/test_execution_run_audit.py`, `tests/test_execution_run_chokepoint.py`); item authority revoked between the two calls; an admin item, a human-only item under a service caller, and two identical write calls. | Each call yields one record under the run trace and one persisted `fleet.call` audit event; the revoked call refuses at call time; the admin item refuses `STEP_UP_REQUIRED` and the human-only item `PRINCIPAL_NOT_ALLOWED` with no gateway call; the identical calls journal under two keys; no record carries program text or argument values. |  |
| T-004 | `ARBORA-PTE-R004` | Integration | Budgets at their defaults (`tests/test_execution_run_budgets.py`); one run over its wall clock, one over its memory limit, one past the call cap. | Expiry ends the sandbox and leaves no process, refusing `TIMEOUT`; the memory end refuses `RESOURCE_LIMIT`, distinct from the timeout; the call past the cap refuses with no effect. |  |
| T-005 | `ARBORA-PTE-R005` | Integration | A destructive-effect item and a write-effect item in the admitted set (`tests/test_execution_run_effects.py`); a program with two writes sent as a dry run, then confirmed; a program whose confirmed run reaches a write the dry run did not. | The destructive call refuses naming the item with no effect; the dry run lists exactly the two writes and performs none; the confirmed run performs exactly those two; the unlisted third write refuses `POLICY_DENIED` with no effect; a confirmation cannot be manufactured. |  |
| T-006 | `ARBORA-PTE-R006` | Contract/integration | The harness code step probe (`tests/test_execution_run_isolation.py`); program text that escapes the language surface and tries to read `/etc/passwd` and `/proc/<server pid>/environ`, open a socket, and read the server environment; a run with the code step or a sandbox layer missing. | Each access attempt fails; only the door carries calls; no server variable or secret is visible; the missing capability refuses UNAVAILABLE and runs nothing. |  |
| T-007 | `ARBORA-PTE-R007` | Integration | One run's door credential (`tests/test_execution_run_credential.py`); a call with no credential, a wrong one, the right one, and the right one after disposal. | Only the minted credential reaches the gate, as the caller over the admitted set; every other call refuses `UNAUTHENTICATED`; the credential is absent from argv, disk and records; after disposal nothing answers. |  |
| T-008 | `ARBORA-PTE-R008` | Unit/integration | The runtime health report over a bound `code_step` probe (`tests/test_execution_run_probe.py`); a layer probe that names `netns`, one that names nothing, one that raises. | `UNAVAILABLE` naming `netns`, probed once across two reads; available; never available on a raise; liveness never fails. |  |
| T-009 | `ARBORA-PTE-R009` | Integration | A program calling `find_tools` through the real invoke pipeline (`tests/test_execution_run_find.py`); a caller with and one without the discovery scope; a cap of one. | Matches marked callable only within the run; an outside tool refuses `UNKNOWN_TOOL`; no scope refuses `SCOPE_REQUIRED`; past the cap `RESOURCE_LIMIT`. |  |
| T-010 | `ARBORA-PTE-R010` | Integration | Five read calls through the real invoke pipeline both ways (`tests/evals/test_composition_bench.py`, planned); an injected clock. | Five sequential round trips against one composed; tokens and latencies per side. |  |
| T-011 | `ARBORA-PTE-R011` | Contract | The code-mode benchmark (`tests/test_execution_run_benchmark.py`); one stubbed door answering a fixed latency per served call; a program of four `server/tool` calls; both sides enter through the production client invoke path, the code-mode request built by the registered `ProgramRunParams` model and validated by the door against it. | Code mode answers the door exactly once, sequential mode one per tool call; the round-trip ratio equals the program's tool count; the code-mode wall time is below the sequential wall time. Known-bad: a fan-out driver making one door call per tool refuses the comparison; an empty program refuses. The benchmark stubs the door only and never production code. |  |

## Negative and boundary cases

- A requested tool name outside the admitted set refuses UNKNOWN_TOOL every time; nothing is silently dropped and nothing is added.
- An unavailable authorization policy at invoke time refuses the run and spawns nothing.
- A registry generation change between admission and a call refuses the call at call time.
- A call that never settles is settled when the run door closes, and the sandbox is disposed in `finally`.
- Output above the cap truncates host-side at the cap and records the truncation.
- A caller raising a budget above its tenant or policy ceiling refuses; a caller lowering a budget succeeds.
- Program text attempting to register, load or unload a tool fails as unknown program content; no registration surface exists.
- The same idempotency key presented twice answers through the existing envelope rule for write operations.

## Quality and release proof

- Focused tests: `uv run pytest tests/test_execution_run_operation.py tests/test_execution_run_admission.py tests/test_execution_run_audit.py tests/test_execution_run_budgets.py tests/test_execution_run_effects.py tests/test_execution_run_isolation.py` (planned). The benchmark proof runs today: `uv run pytest tests/test_execution_run_benchmark.py`.
- Repository gates: `python3 scripts/check_public_specs.py`, `uvx --from pre-commit==4.6.0 pre-commit run --files <paths>` (commit stage), `pre-commit run --hook-stage pre-push`, and the pipelines `spec` group; no suppression, whitelist or ratchet.
- Served proof: one composed run of two admitted read tools over MCP `act` and HTTP `POST /api/v1/execution/run` against a deployed runtime, with the per-call audit records and the run identifiers verified; completed acceptance requires this probe against landed code.
