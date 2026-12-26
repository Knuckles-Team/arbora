"""Stored run events hold no argument value and no tool answer (ARBORA-A2A-R022.5)."""

from __future__ import annotations

import json
from copy import deepcopy
from types import SimpleNamespace
from typing import Any

import pytest

from arbora import agent_runs
from arbora.core.call_secrets import call_secrets
from arbora.core.stored_run_event import stored_event

pytestmark = pytest.mark.spec("ARBORA-A2A-R022.5")

CANARY = "blue garden wall"


def _step(**changes: Any) -> dict[str, Any]:
    record = {
        "task_id": "open",
        "server": "house",
        "tool": "open",
        "arguments": {"door": {"code": CANARY}, "note": CANARY},
        "outcome": "completed",
        "result": {"said": CANARY},
        "elapsed_seconds": 0.5,
    }
    record.update(changes)
    return {
        "type": "task_completed",
        "run_id": "run-1",
        "step": 1,
        "output": record["result"],
        "tool_step": record,
        **record,
    }


def _written(event: dict[str, Any]) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    engine = SimpleNamespace(create_node=lambda _id, _label, row: rows.append(row))
    agent_runs.record_run_event(event, engine_provider=lambda: engine)
    (row,) = rows
    return row


def test_the_state_of_a_run_stays_readable_when_a_secret_equals_its_word() -> None:
    ended = {"status": "completed", "run_id": "run-1", "output": "It is completed."}
    event = {"type": "graph_complete", "run_id": "run-1", "step": 2, "result": ended}
    with call_secrets() as secrets:
        secrets.learn(["completed", "graph_complete"])
        payload = json.loads(_written(event)["payload"])
    assert payload["type"] == "graph_complete"
    assert payload["result"]["status"] == "completed"
    assert payload["result"]["output"] == "It is [REDACTED_SECRET]."


def test_a_tool_step_is_stored_with_names_outcome_and_size() -> None:
    event = _step()
    before = deepcopy(event)
    row = _written(event)
    assert CANARY not in json.dumps(row)
    payload = json.loads(row["payload"])
    masked = {"door": "[NOT_SHOWN]", "note": "[NOT_SHOWN]"}
    size = {"size": len(json.dumps({"said": CANARY}))}
    for held in (payload, payload["tool_step"]):
        assert held["arguments"] == masked
        assert (held["outcome"], held["result"]) == ("completed", size)
        assert (held["server"], held["tool"]) == ("house", "open")
    assert payload["output"] == size
    assert event == before


@pytest.mark.parametrize("arguments", [json.dumps({"code": CANARY}), [CANARY], None])
def test_arguments_that_are_no_object_are_masked_as_a_whole(arguments: Any) -> None:
    row = _written(_step(arguments=arguments, result=CANARY))
    assert CANARY not in json.dumps(row)


def test_an_error_keeps_its_code_and_not_the_words_of_the_tool() -> None:
    refused = stored_event(_step(error="TOOL_NOT_ALLOWED"))
    assert refused["error"] == refused["tool_step"]["error"] == "TOOL_NOT_ALLOWED"
    failed = stored_event(_step(error=f"no such door: {CANARY}"))
    assert CANARY not in json.dumps(failed)


def test_a_result_that_is_no_json_does_not_fail_the_run() -> None:
    loop: dict[str, Any] = {"said": CANARY}
    loop["self"] = loop
    event = {"type": "task_completed", "run_id": "r", "tool_step": {"result": loop}}
    assert stored_event(event)["tool_step"] == {"result": "[NOT_SHOWN]"}


@pytest.mark.parametrize("kind", ["ToolCallFailed", "ToolCallRefused"])
def test_a_run_that_a_tool_ended_keeps_the_kind_of_error(kind: str) -> None:
    error = f"{kind}: no such door: {CANARY}"
    event = {"type": "error", "run_id": "r", "error": error, "result": {"error": error}}
    stored = stored_event(event)
    assert (stored["error"], stored["result"]["error"]) == (kind, kind)
    budget = {"type": "error", "error": "budget: run timed out"}
    assert stored_event(budget) == budget


def test_the_answer_of_a_run_is_stored_as_it_is() -> None:
    event = {"type": "graph_complete", "run_id": "r", "result": {"output": "Done."}}
    assert stored_event(event) == event


def test_the_record_that_the_harness_builds_holds_no_value() -> None:
    """The record comes from the harness, so a new field in it is seen here."""
    from meristem.graph import dependency

    call: Any = SimpleNamespace(server="house", tool="open")
    task: Any = SimpleNamespace(task_id="open", call=call)
    record = dependency._record(
        task,
        arguments={"code": CANARY},
        outcome="failed",
        result={"said": CANARY},
        error=f"refused: {CANARY}",
    )
    event = {"type": "task_failed", "run_id": "r", "step": 1, "tool_step": record}
    assert CANARY not in json.dumps(stored_event(event))
