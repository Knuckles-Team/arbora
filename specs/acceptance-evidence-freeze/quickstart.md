# ARBORA-ACCEPTANCE — Quickstart

Run the shipped P1 tests (`ARBORA-ACCEPTANCE-R006.1.1` and `R006.1.2`) on one node with the in-process stack of `ARBORA-ACCEPTANCE-R006.5`:

```
uv run pytest tests/scenarios/test_p1_closed_loop.py
```

The full scenario of `ARBORA-ACCEPTANCE-R006.1` is planned. It passes when the claim returns with all provenance fields, the trace links it to the run, and the foreign tenant and stopped-engine steps refuse with stable codes.

Run the acceptance checker with `uv run python scripts/check_acceptance_evidence.py`.
