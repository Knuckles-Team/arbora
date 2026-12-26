# Contract — the program tool of the harness

Provider: meristem MERISTEM-RUN-R037
Provider: meristem MERISTEM-RUN-R037.1
Provider: meristem MERISTEM-RUN-R037.2
Provider: meristem MERISTEM-RUN-R037.3
Provider: meristem MERISTEM-RUN-R037.4
Provider: meristem MERISTEM-RUN-R037.5
Provider: meristem MERISTEM-RUN-R040
Provider: meristem MERISTEM-HARNESS-CYCLE-R022.9
Provider: medulla MEDULLA-DECISION-ENGINE-R135.18
Consumer: arbora ARBORA-PTE-R001
Consumer: arbora ARBORA-PTE-R003
Consumer: arbora ARBORA-PTE-R004
Consumer: arbora ARBORA-PTE-R005
Consumer: arbora ARBORA-PTE-R005.1
Consumer: arbora ARBORA-PTE-R006
Consumer: arbora ARBORA-PTE-R008
Consumer: arbora ARBORA-PTE-R012
Consumer: arbora ARBORA-PTE-R013

## Wire shape

Arbora gives the harness the tools of a run, the bounds of a program and the pool of closed processes. The model gets one tool, `run_code`, with one argument, the text of the program. Each tool of the run is a function in it. A call inside goes back to arbora with the id of its program and its number. Arbora judges it and answers with a result, a refusal or a wait. The harness answers the model with the result, the printed text and the calls that were made. The usage of the run counts programs, and the counts of the calls inside travel apart as `program_reads` and `program_changes`.

## Refusal codes

- `PROGRAM_TOOL_UNAVAILABLE`: no closed process can be made. No program runs, and `execution.run` answers `UNAVAILABLE`.
- `PROGRAM_CALLS_SPENT`: the count of calls inside is used up. The call is not sent, and the run goes on.

## Authoritative types

- Provider: `ProgramBounds`, `ProgramCalls` and the pool of workers in the harness (`meristem/harness/program_tool.py`, `meristem/runtime/program_pool.py`).
- Consumer: `arbora/agent_runs.py` and `arbora/api/ops/composed_execution.py`. Arbora holds no interpreter and no process of its own.

## Test vectors

- Consumer: `tests/execution/test_run_operation.py::test_the_operation_and_a_run_give_the_same_result` (planned).
- Provider: `tests/harness/test_program_tool.py` in the harness.
