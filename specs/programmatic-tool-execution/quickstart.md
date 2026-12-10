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

A destructive item refuses by name with no effect. A dry run lists the exact
writes under one plan and performs none; the confirmed run performs exactly
the approved writes and refuses an unlisted one.

## Scenario 4 — the program runs in the harness code step (R004, R006, R007)

```bash
uv run pytest tests/test_execution_run_isolation.py tests/test_execution_run_budgets.py tests/test_execution_run_credential.py
```

Program text that escapes the language surface reads no host file, opens no
socket but the run door and sees only the run's two variables. A missing code
step or sandbox layer refuses `UNAVAILABLE` and runs nothing. Only the run's
credential reaches the door, and nothing does after disposal.
