# ARBORA-MONITORING — Quickstart

Governing spec: [spec.md](spec.md).

The shortest path that shows the loop is the served test `tests/monitoring/test_cases.py::test_event_is_admitted_through_the_engine_only`. Run it with `uv run pytest tests/monitoring -q`.

1. Post a version 4 alert body to `/api/fleet/events?source=alertmanager` with the receiver token.
2. Read the stored event and see the five new fields.
3. Run the reconcile job once and see no second event.
4. Stop the heartbeat for two intervals and see the `MONITORING_BLIND` event.
5. Read `arbora_notify_failed_total` on the metrics endpoint and see 0 while one notify path works.
6. Post one alert twice with the same `startsAt` and see one event and one task.
