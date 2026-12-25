"""A run that ended with an open question is not done (ARBORA-A2A-R039)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a import run_questions
from arbora.a2a.run_questions import QUESTIONS_KEY, open_questions, questions_note
from arbora.api.invoke.asked_questions import QuestionState
from arbora.api.ops.agents import task_record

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
    assert await questions_note(object, {}, "run") == {}


def _session() -> Any:
    actor = SimpleNamespace(
        actor_id="usr:1", authenticated=True, actor_type="human", delegated=False
    )
    return SimpleNamespace(actor=actor, tenant="tenant:one")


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
    item = {
        "work_item_id": "item",
        "status": "succeeded",
        "metadata": {QUESTIONS_KEY: asked},
    }
    facts = await open_questions(Port(), _session(), item)
    body = {
        "id": "a2a-task-1",
        "status": {"state": "completed"},
        "metadata": {"arbora": facts},
    }
    record = task_record(SimpleNamespace(model_dump=lambda **_k: body))
    assert record["message"] == message
    assert record["state"] == ("open_questions" if message else "done")
    assert len(record["open_questions"]) == (len(states) if message else 0)
