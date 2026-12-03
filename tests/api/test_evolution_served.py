"""The evolution operations served through the real invoke pipeline (ARBORA-OPS-R022.2)."""

from __future__ import annotations

from typing import Any

import pytest

from tests.api._served_support import person, route_methods
from tests.test_served_operation_api import _call, _value, served  # noqa: F401


class Loops:
    """One engine's loop state, keyed by loop id."""

    def __init__(self) -> None:
        self.state = {"L1": "running"}
        self.jobs: dict[str, str] = {}
        self.calls: list[str] = []
        self.rows: list[dict[str, Any]] = []

    def status(self, params: dict[str, Any], principal: str) -> Any:
        self.calls.append("Loops")
        return {
            "instance": {"state": self.state[params["op"]["loop_id"]]},
            "transitions": [{"at_ms": 1}],
        }

    def proposals(self, params: dict[str, Any], principal: str) -> Any:
        self.calls.append("RevisionProposalList")
        return {"rows": self.rows, "next_cursor": None}

    def job(self, params: dict[str, Any], principal: str) -> Any:
        op = params["op"]
        if "Submit" in op:
            self.calls.append("Submit")
            return {"id": "job-1"}
        self.calls.append("SchedulePause")
        self.state[op["SchedulePause"]["name"]] = "paused"
        return {"state": "paused"}


@pytest.fixture
def loops(served: Any, monkeypatch: pytest.MonkeyPatch) -> tuple[Any, Loops]:  # noqa: F811
    http, client = served
    engine = Loops()
    route_methods(
        client,
        {
            "Loops": engine.status,
            "AnalyticsJob": engine.job,
            "RevisionProposalList": engine.proposals,
        },
        monkeypatch,
        {
            "fixture-verified": person(
                "one", extra_scopes=("loops:read", "loops:control")
            ),
            "fixture-reader": person("two", extra_scopes=("loops:read",)),
        },
    )
    return http, engine


@pytest.mark.spec("ARBORA-OPS-R022.2")
@pytest.mark.spec("ARBORA-OPS-R022.2.1")
@pytest.mark.spec("ARBORA-OPS-R022.2.4")
@pytest.mark.spec("ARBORA-OPS-R022.2.5")
def test_scopes_idempotent_run_and_pause(loops: tuple[Any, Loops]) -> None:
    http, engine = loops
    status = _value(_call(http, "evolution.loops.status", {"loop_id": "L1"}))
    assert status == {"state": "running", "last_run_ms": 1, "next_run_ms": None}
    key = {"Idempotency-Key": "run-1"}
    # The pinned engine lacks TaskQueueEnqueue: the run refuses and
    # claims nothing (the pin-lag guard runs first).
    ran = _call(http, "evolution.loops.run", {"loop_id": "L1"}, **key)
    assert ran.status_code == 503 and "UNAVAILABLE" in ran.text
    assert "Submit" not in engine.calls
    missing_key = _call(http, "evolution.loops.run", {"loop_id": "L1"})
    assert missing_key.status_code == 400
    reader = {"Authorization": "Bearer fixture-reader"}
    refused = _call(http, "evolution.loops.run", {"loop_id": "L1"}, **key, **reader)
    assert refused.status_code == 403
    paused = _value(
        _call(
            http,
            "evolution.loops.pause",
            {"loop_id": "L1"},
            **{"Idempotency-Key": "p1"},
        )
    )
    assert paused == {"state": "paused"}
    assert (
        _value(_call(http, "evolution.loops.status", {"loop_id": "L1"}))["state"]
        == "paused"
    )


@pytest.mark.spec("ARBORA-OPS-R981")
def test_proposal_rows_carry_runs_traces_progress_and_metric_keys(
    loops: tuple[Any, Loops],
) -> None:
    http, engine = loops
    row: dict[str, Any] = {
        "id": "p1",
        "stage": "proposed",
        "digest": "d1",
        "revision": 1,
        "subject_kind": "skill",
        "technique": "t",
        "arm": "a",
        "config_digest": "c",
        "source_run_ids": ["r1"],
        "trace_digests": ["0" * 64],
        "progress_state": "evaluated",
        "coverage": {"expected_runs": 1, "recorded_runs": 1, "missing_runs": 0},
        "metric_window": {"start_ms": 1, "end_ms": 2},
        "schema_revision": 1,
    }
    engine.rows = [row]
    item = _value(_call(http, "evolution.proposals.list", {}))["items"][0]
    assert item["state"] == "proposed" and item["technique"] == "t"
    assert item["source_run_ids"] == ["r1"] and item["progress_state"] == "evaluated"
    engine.rows = [{k: v for k, v in row.items() if k != "arm"}]
    refused = _call(http, "evolution.proposals.list", {})
    assert refused.status_code == 503 and "UNAVAILABLE" in refused.text
