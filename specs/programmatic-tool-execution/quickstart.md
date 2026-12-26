# ARBORA-PTE — Quickstart

How to run the proof of each row. The tests use a scripted model, prepared connectors
and two tenants. No private network is required.

## Scenario 1 — a program with two reads (R001, R002, R007)

```bash
uv run pytest tests/execution/test_run_operation.py tests/test_execution_run_admission.py
```

The operation and a run give the same result, and no confirmation is asked. A name
outside of the given tools is unknown.

## Scenario 2 — each call inside is judged (R003, R009, R012)

```bash
uv run pytest tests/execution/test_calls_inside.py tests/execution/test_find_inside.py tests/execution/test_typed_functions.py
```

A right that is taken away refuses the next call. Two equal calls are two calls.

## Scenario 3 — a program waits for a person (R005, R005.1, R005.2)

```bash
uv run pytest tests/execution/test_program_waits.py tests/execution/test_program_parked.py
```

A held call in the middle of a program is sent once after the yes. After a no, a stop
or a lost right it is not sent. A long wait is put aside, and a restart repeats nothing.

## Scenario 4 — bounds and the closed process (R004, R006, R008)

```bash
uv run pytest tests/execution/test_bounds.py tests/execution/test_isolation.py tests/execution/test_isolation_health.py
```

A program reaches no file, no variable and no network. Health names each missing layer.

## Scenario 5 — the saving (R011)

```bash
uv run pytest tests/execution/test_saving.py
```

The same tasks run with programs and with one request for each call. The results are
equal, and the report names the numbers of both ways.
