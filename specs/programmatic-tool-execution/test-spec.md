# ARBORA-PTE — Test specification

Governing spec: [spec.md](spec.md).

Every assertion runs against the landed code and reports a pass/fail result. Each row test binds its row through the repository's spec-mark convention. A source test is not served acceptance; the served proof below runs against a deployed runtime.

| Test ID | Requirement | Level | Setup and input | Expected observation | Evidence |
|---|---|---|---|---|---|
| T-001 | `ARBORA-PTE-R001` | Integration | One program with two reads, sent by the operation and by a run (`tests/execution/test_run_operation.py`, planned). | Both give one result, and no confirmation is asked on a fresh engine. |  |
| T-002 | `ARBORA-PTE-R002` | Contract | The admitted-set projection (`tests/test_execution_run_admission.py`, planned); a requested subset naming one admitted and one outside tool. | The intersection exposes the admitted tool only; the outside name refuses UNKNOWN_TOOL and never executes; no registration entry point exists. |  |
| T-003 | `ARBORA-PTE-R003` | Integration | A program with calls before and after a right is taken away, in two tenants (`tests/execution/test_calls_inside.py`, planned). | The later call is refused by name, and the audit has one entry for each call. |  |
| T-004 | `ARBORA-PTE-R004` | Integration | An endless loop, a program that fills its memory, and two steps that change side by side (`tests/execution/test_bounds.py`, planned). | Each ends by the name of its bound, and the changes never exceed it. |  |
| T-005 | `ARBORA-PTE-R005` | Integration | A program with a read, a held call that moves money, and a read after it (`tests/execution/test_program_waits.py`, planned). | The held call leaves once after the yes, and nothing that was done is repeated. |  |
| T-005.1 | `ARBORA-PTE-R005.1` | Integration | A waiting program that passes its time, and one during a restart (`tests/execution/test_program_parked.py`, planned). | The call is sent once after the yes, and finished calls are not repeated. |  |
| T-005.2 | `ARBORA-PTE-R005.2` | Integration | A program that asks for the refused call in a loop (`tests/execution/test_program_waits.py`, planned). | One question is shown, and the run ends by name at its number. |  |
| T-006 | `ARBORA-PTE-R006` | Integration | A program that tries files, variables and the network (`tests/execution/test_isolation.py`, planned). | Every try fails, and no secret of the host is in an answer. |  |
| T-007 | `ARBORA-PTE-R007` | Integration | A program that searches for a token, and one that names a tool of another step (`tests/execution/test_calls_inside.py`, planned). | No token is found, and the other tool is unknown. |  |
| T-ARBORA-PTE-R007.1 | `ARBORA-PTE-R007.1` | Unit | `tests/core/test_socket_folder.py`: a short temporary folder, one with a path of over 120 characters, and no short folder at all. | The socket opens in the first cases, in a private folder that is gone afterwards. Without a short folder the refusal names the setting, and the log names the folder. |
| T-008 | `ARBORA-PTE-R008` | Integration | A probe with all layers, one without a layer, and an operator who demands it (`tests/execution/test_isolation_health.py`, planned). | Health names the layer, and with the demand no program runs. |  |
| T-009 | `ARBORA-PTE-R009` | Integration | Two persons with different connectors and one program (`tests/execution/test_find_inside.py`, planned). | Each finds the own tools only, and a call is judged as by hand. |  |
| T-010 | `ARBORA-PTE-R010` | Integration | Five read calls through the real invoke pipeline both ways (`tests/evals/test_composition_bench.py`, planned); an injected clock. | Five sequential round trips against one composed; tokens and latencies per side. |  |
| T-011 | `ARBORA-PTE-R011` | Integration | The 18 use cases with a scripted model and prepared connectors (`tests/execution/test_saving.py`, planned). | Results are equal, and the numbers of both ways are in the report. |  |
| T-012 | `ARBORA-PTE-R012` | Integration | A catalogue with 111 connectors and two tenants (`tests/execution/test_typed_functions.py`, planned). | The function follows the schema, and no value of an answer is in a shape. |  |

## Negative and boundary cases

- A requested tool name outside the admitted set refuses UNKNOWN_TOOL every time; nothing is silently dropped and nothing is added.
- An unavailable authorization policy at invoke time refuses the run and starts no program.
- A registry generation change between admission and a call refuses the call at call time.
- A call that never settles is ended with its run, and the process of the program ends with it.
- Output above the cap truncates host-side at the cap and records the truncation.
- A caller raising a budget above its tenant or policy ceiling refuses; a caller lowering a budget succeeds.
- Program text attempting to register, load or unload a tool fails as unknown program content; no registration surface exists.
- The same idempotency key presented twice answers through the existing envelope rule for write operations.

## Quality and release proof

- Focused tests: `uv run pytest tests/execution tests/test_execution_run_admission.py` (planned).
- Repository gates: `python3 scripts/check_public_specs.py`, `uvx --from pre-commit==4.6.0 pre-commit run --files <paths>` (commit stage), `pre-commit run --hook-stage pre-push`, and the pipelines `spec` group; no suppression, whitelist or ratchet.
- Served proof: one composed run of two admitted read tools over MCP `act` and HTTP `POST /api/v1/execution/run` against a deployed runtime, with the per-call audit records and the run identifiers verified; completed acceptance requires this probe against landed code.
