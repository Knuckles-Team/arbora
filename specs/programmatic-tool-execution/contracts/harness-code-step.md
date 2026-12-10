# Contract — harness code step for composed execution

Provider: meristem MERISTEM-HARNESS-CYCLE-R097
Provider: meristem MERISTEM-HARNESS-CYCLE-R103
Consumer: arbora ARBORA-PTE-R006
Consumer: arbora ARBORA-PTE-R007
Consumer: arbora ARBORA-PTE-R008

## Wire shape

Arbora's `execution.run` hands the harness one code step: the program text, the admitted tool names, the received budgets (wall time, memory, process count, grace) and the door endpoint the script may reach. The environment allowlist carries exactly `ARBORA_RUN_DOOR` and `ARBORA_RUN_CREDENTIAL` (ARBORA-PTE-R007); the sandbox passes them by name and value and inherits nothing else. The harness runs the script in its program sandbox and answers the step result: the script's return value and how it ended (`exited` with its code, `wall_time_exceeded` or `memory_exceeded`). Every tool call the script makes is a served operation call back through the door; the harness performs no call of its own. The startup probe of ARBORA-PTE-R008 reads the same sandbox layers. One trial launch of the code step's launcher reports each missing layer in the runtime health.

## Refusal codes

`SANDBOX_CAPABILITY_MISSING`: a sandbox layer is unavailable; arbora answers `UNAVAILABLE` naming it and no program text runs. `SANDBOX_ARGV_INVALID`: the step is malformed; arbora answers `INTERNAL`.

## Authoritative types

The code step and the sandbox, its limits and its outcome are owned by meristem (`MERISTEM-HARNESS-CYCLE-R097`, `MERISTEM-HARNESS-CYCLE-R103`). Arbora holds no runner and no copy of the sandbox.

## Test vectors

`tests/test_execution_run_isolation.py::test_program_text_reaches_no_server_file_or_secret`, `tests/test_execution_run_credential.py::test_the_run_credential_is_bound_scoped_and_revoked_at_disposal`, `tests/test_execution_run_isolation.py::test_missing_runtime_refuses_unavailable_with_no_degraded_path` and `tests/test_execution_run_probe.py::test_every_layer_present_reports_execution_run_available`.
