# ARBORA-PTE — Quickstart

How to run the proof of each row. Tests use local fixtures, a fake fleet
gateway and the real invoke pipeline over the production registry; no private
network is required.

## Scenario 1 — compose two admitted reads (R001, R002)

```bash
uv run pytest tests/test_execution_run_operation.py tests/test_execution_run_admission.py
```

`execution.run` is registered and listed; a requested name outside the admitted
set refuses `UNKNOWN_TOOL` before anything runs.

## Scenario 2 — every inner call takes the fleet.call chokepoint (R003)

```bash
uv run pytest tests/test_execution_run_audit.py tests/test_execution_run_chokepoint.py
```

Each inner call persists its own `fleet.call` audit event; an admin item
refuses `STEP_UP_REQUIRED` and a human-only item called by a service refuses
`PRINCIPAL_NOT_ALLOWED`, each with no gateway call.

## Scenario 3 — effects (R005)

```bash
uv run pytest tests/test_execution_run_effects.py
```

A destructive item refuses by name with no effect. The write preview
(`test_writes_run_only_from_the_approved_preview_list`) is planned with its
slice.

## Scenario 4 — the program runs in the harness code step (R004, R006)

```bash
uv run pytest tests/test_execution_run_isolation.py tests/test_execution_run_budgets.py
```

A missing code step or sandbox layer refuses `UNAVAILABLE` and runs nothing.
The isolation probe (`test_program_text_reaches_no_server_file_or_secret`) is
planned with the consumer slice that hands the program to the harness code
step.
