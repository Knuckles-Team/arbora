# ARBORA-PTE — Quickstart

How to run the proof of each row. Tests use local fixtures and a stub or
loopback served surface; no private network is required. The proofs of
R001 to R006 are planned with their rows; the benchmark proof below runs on
this branch because it drives the `execution.run` interface over a stubbed
door and needs no served operation.

## Scenario 1 — code mode against sequential calls (R007)

```bash
uv run pytest tests/test_execution_run_benchmark.py
```

The benchmark compares code mode — one program calling several tools in one
`execution.run` — against sequential `fleet.call` for the same tools, over a
stubbed door. Code mode answers the door exactly once, sequential mode once
per tool call; the round trips and the wall time are measured for both. A
fan-out driver that makes one door call per tool refuses the comparison, and
an empty program refuses. The row needs `execution.run` to land for the
served verification; until then the benchmark drives the R001 interface.
