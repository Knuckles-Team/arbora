"""A run that ended with an open question is not done (ARBORA-A2A-R039)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a import run_questions
from arbora.a2a.run_questions import (
    DOUBTS_KEY,
    QUESTIONS_KEY,
    open_questions,
    questions_note,
)
from arbora.api.invoke.asked_questions import QuestionState
from arbora.api.ops.agents import task_record
from arbora.work_items import WAITS_KEY

pytestmark = pytest.mark.spec("ARBORA-A2A-R039")


def _call(outcome: str, **more: str) -> dict[str, str]:
    return {"op": "fleet.call", "server": "s", "tool": "t", "outcome": outcome, **more}


def _records(monkeypatch: pytest.MonkeyPatch, *calls: dict[str, str]) -> None:
    rows = [{"payload": json.dumps(call)} for call in calls]
    monkeypatch.setattr(run_questions, "read_run_records", lambda *_a: (rows, None))


async def test_the_record_keeps_what_the_run_did_not_get_to_send(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _records(
        monkeypatch,
        _call("asked", approval_id="one"),
        _call("asked", approval_id="one"),
        _call("asked", approval_id="two"),
        _call("ok", answers="two"),
        _call("ok"),
    )
    kept = (await questions_note(object, {}, "run"))[QUESTIONS_KEY]
    assert kept == [
        {"approval_id": "one", "op": "fleet.call", "server": "s", "tool": "t"}
    ]
    _records(monkeypatch, _call("ok"))
    assert await questions_note(object, {}, "run") == {}


async def test_an_unreadable_record_does_not_end_the_run_as_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def away(*_a: Any) -> Any:
        raise RuntimeError("engine away")

    monkeypatch.setattr(run_questions, "read_run_records", away)
    note = await questions_note(object, {}, "run")
    assert note == {DOUBTS_KEY: {"record_unread": True, "calls": [], "count": 0}}


@pytest.mark.spec("ARBORA-A2A-R039.1")
@pytest.mark.parametrize(
    ("rows", "doubts"),
    [
        (None, {"record_unread": True, "unknown_calls": 0}),
        ([_call("ok"), _call("unknown")], {"record_unread": False, "unknown_calls": 1}),
        ([_call("unknown")] * 30, {"record_unread": False, "unknown_calls": 20}),
    ],
)
async def test_a_run_whose_calls_are_not_known_needs_a_look(
    monkeypatch: pytest.MonkeyPatch, rows: Any, doubts: dict[str, Any]
) -> None:
    held = rows and [{"payload": json.dumps(call)} for call in rows]
    monkeypatch.setattr(run_questions, "read_run_records", lambda *_a: (held, None))
    record = await _shown(await questions_note(object, {}, "run"), None)
    assert record["state"] == "needs_check"
    assert record["record_unread"] is doubts["record_unread"]
    assert len(record["unknown_calls"]) == doubts["unknown_calls"]
    wanted = (
        "can not be read"
        if rows is None
        else f"how {len(rows) if len(rows) > 2 else 1} call"
    )
    assert wanted in record["message"]


@pytest.mark.spec("ARBORA-A2A-R039.1")
async def test_a_doubt_and_a_question_are_both_told(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _records(monkeypatch, _call("asked", approval_id="one"), _call("unknown"))

    class Port:
        async def state(self, *_which: str) -> QuestionState:
            return QuestionState.OPEN

    record = await _shown(await questions_note(object, {}, "run"), Port())
    assert record["state"] == "needs_check" and len(record["open_questions"]) == 1
    assert "1 question to you is open" in record["message"]
    assert "how 1 call ended" in record["message"]


def _session() -> Any:
    actor = SimpleNamespace(
        actor_id="usr:1", authenticated=True, actor_type="human", delegated=False
    )
    return SimpleNamespace(actor=actor, tenant="tenant:one")


async def _shown(metadata: dict[str, Any], port: Any) -> dict[str, Any]:
    """The record of a finished run as its person reads it."""
    item = {"work_item_id": "item", "status": "succeeded", "metadata": metadata}
    body = {
        "id": "a2a-task-1",
        "status": {"state": "completed"},
        "metadata": {"arbora": await open_questions(port, _session(), item)},
    }
    return task_record(SimpleNamespace(model_dump=lambda **_k: body))


@pytest.mark.parametrize(
    ("states", "message"),
    [
        (["open"], "Ended, 1 question to you is open."),
        (["open", "approved"], "Ended, 2 questions to you are open."),
        (["sent", "denied"], None),
        (["expired"], None),
    ],
)
async def test_the_state_follows_what_became_of_the_questions(
    states: list[str], message: str | None
) -> None:
    left = iter(states)

    class Port:
        async def state(self, *_which: str) -> QuestionState:
            return QuestionState(next(left))

    one = {"op": "fleet.call", "server": "s", "tool": "t"}
    asked = [{"approval_id": f"a{n}", **one} for n in range(len(states))]
    record = await _shown({QUESTIONS_KEY: asked}, Port())
    assert record["message"] == message
    assert record["state"] == ("open_questions" if message else "done")
    assert len(record["open_questions"]) == (len(states) if message else 0)


@pytest.mark.parametrize("status", ["leased", "running"])
async def test_a_run_that_waits_names_its_question_while_it_waits(status: str) -> None:
    """The person needs no right to read all approvals to see what their run asks."""
    looked: list[tuple[str, ...]] = []
    names = {"approval_id": "one", "op": "fleet.call", "server": "s", "tool": "t"}

    class Port:
        async def shown(self, *which: str) -> tuple[dict[str, str], QuestionState]:
            looked.append(which)
            is_open = which[-1] == "one"
            return names, QuestionState.OPEN if is_open else QuestionState.DENIED

    metadata = {WAITS_KEY: {"one": "then", "two": "then"}}
    item = {"work_item_id": "item", "status": status, "metadata": metadata}
    found = await open_questions(Port(), _session(), item)
    assert found["openQuestions"] == [{**names, "state": "open"}]
    assert found["message"] == "Waits for your decision, open questions: 1."
    assert looked == [("tenant:one", "usr:1", "item", one) for one in ("one", "two")]
    assert await open_questions(Port(), _session(), {**item, "status": "failed"}) == {}
