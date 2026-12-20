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
        self.proposal_rows: list[dict[str, Any]] = []

    def status(self, params: dict[str, Any], principal: str) -> Any:
        self.calls.append("Loops")
        return {
            "instance": {"state": self.state[params["op"]["loop_id"]]},
            "transitions": [{"at_ms": 1}],
        }

    def proposals(self, params: dict[str, Any], principal: str) -> Any:
        self.calls.append("RevisionProposalList")
        return {"rows": self.proposal_rows, "next_cursor": None, "schema_version": 1}

    def enqueue(self, params: dict[str, Any], principal: str) -> Any:
        self.calls.append("TaskQueueEnqueue")
        return {"task_id": f"task:{params['idempotency_key']}"}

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
            "TaskQueueEnqueue": engine.enqueue,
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
    ran = _value(_call(http, "evolution.loops.run", {"loop_id": "L1"}, **key))
    assert ran == {"task_id": "task:run-1"}
    assert "TaskQueueEnqueue" in engine.calls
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
    from tests.api.test_evolution_ops import engine_proposal_row

    http, engine = loops
    engine.proposal_rows = [engine_proposal_row("p1")]
    [item] = _value(_call(http, "evolution.proposals.list", {}))["items"]
    assert item["id"] == "p1" and item["state"] == "evaluated"
    assert item["technique"] == "reflexion" and item["arm"] == "b"
    assert item["source_run_ids"] == ["run-1", "run-2"]
    assert len(item["trace_digests"]) == 2
    assert item["progress_state"] == "measuring"
    assert item["coverage"] == {
        "expected_runs": 4,
        "recorded_runs": 2,
        "missing_runs": 2,
    }
    assert item["metric_window"] == {"start_ms": 10, "end_ms": 20}
    engine.proposal_rows = [
        {k: v for k, v in engine_proposal_row("p2").items() if k != "arm"}
    ]
    refused = _call(http, "evolution.proposals.list", {})
    assert refused.status_code == 503 and "UNAVAILABLE" in refused.text
