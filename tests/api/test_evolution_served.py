"""The evolution operations served through the real invoke pipeline (ARBORA-OPS-R022.2)."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.ops.registry_factory import get_registry
from tests.api._served_support import person, route_methods
from tests.test_served_operation_api import _call, _value, served  # noqa: F401


class Loops:
    """One engine's loop state, keyed by loop id."""

    def __init__(self) -> None:
        self.jobs: dict[str, str] = {}
        self.calls: list[str] = []
        self.proposal_rows: list[dict[str, Any]] = []

    def status(self, params: dict[str, Any], principal: str) -> Any:
        self.calls.append("Loops")
        return {
            "instance": {"state": "running"},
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


@pytest.mark.spec("ARBORA-OPS-R022.2.1")
@pytest.mark.spec("ARBORA-OPS-R022.2.4")
@pytest.mark.spec("ARBORA-OPS-R022.2.5")
@pytest.mark.parametrize("act", ["status", "run", "pause"])
def test_nothing_offers_a_loop_that_nobody_can_stop(
    loops: tuple[Any, Loops], act: str
) -> None:
    """No list names the three, and a call reaches no engine method."""
    http, engine = loops
    op_id = f"evolution.loops.{act}"
    assert op_id not in {op.id for op in get_registry()}
    answer = _call(http, op_id, {"loop_id": "L1"}, **{"Idempotency-Key": "k"})
    assert answer.status_code in {404, 405}
    assert engine.calls == []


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
