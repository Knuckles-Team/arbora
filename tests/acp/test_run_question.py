"""A held call of a run is shown where the person is (ARBORA-ACP-R001.11.11)."""

from __future__ import annotations

import asyncio
import contextvars
from typing import Any

import pytest

from arbora.acp.run_question import RunQuestions

pytestmark = pytest.mark.spec("ARBORA-ACP-R001.11.11")

_WHERE = contextvars.ContextVar("where", default="outside")
_ALLOWED = {"approve": {"allowed": True}, "deny": {"allowed": True}}
_CALL = {
    "op": "fleet.call",
    "server": "mail",
    "arguments": {"to": "stranger@example.test", "body": "salary: 12345"},
}


def _item(**more: Any) -> dict[str, Any]:
    known = {"approval_id": "a", "op": "fleet.call", "plan_digest": "sha256:d"}
    about = {
        "money": False,
        "why_asked": "rule",
        "state": "pending",
        "decide": _ALLOWED,
    }
    return {**known, **about, **more}


class Person:
    def __init__(self, answer: str | None, item: dict[str, Any]) -> None:
        self.answer, self.item = answer, item
        self.asked: list[Any] = []
        self.told: list[Any] = []
        self.sent: list[tuple[str, dict[str, Any], str]] = []

    async def ask_person(self, session: str, *question: Any) -> str | None:
        self.asked.append(question)
        return self.answer

    async def tell_person(self, session: str, update: Any) -> None:
        self.told.append(update)

    async def ask(self, op: str, params: dict[str, Any]) -> dict[str, Any]:
        self.sent.append((op, params, _WHERE.get()))
        return {"item": self.item}

    async def shown(self) -> None:
        questions = RunQuestions("s", self, self.ask, contextvars.copy_context())
        _WHERE.set("inside the run")
        await questions.show("a", _CALL)


def _texts(call: Any) -> list[str]:
    return [part.content.text for part in call.content]


@pytest.mark.parametrize(
    ("answer", "decision"), [("allow_once", "approved"), ("reject", "denied")]
)
async def test_the_question_shows_the_whole_call_and_arbora_judges_the_answer(
    answer, decision
):
    person = Person(answer, _item())
    await person.shown()
    [(call, options, about)] = person.asked
    why, text = _texts(call)
    assert why == "rule"
    assert "stranger@example.test" in text and "salary: 12345" in text
    assert call.raw_input == _CALL
    # No comes first, and no yes covers more than this one call.
    assert [one.option_id for one in options] == ["reject", "allow_once"]
    assert about["digest"] == "sha256:d" and about["kind"] == "connector"
    op, params, where = person.sent[-1]
    assert (op, params["decision"]) == ("approvals.decide", decision)
    assert params["plan_digest"] == "sha256:d"
    # The person answers for themselves; no right or mark of the run is with it.
    assert where == "outside"


async def test_a_question_without_an_answer_decides_nothing():
    person = Person(None, _item())
    await person.shown()
    assert [op for op, *_ in person.sent] == ["approvals.get"]


async def test_who_can_not_decide_here_reads_where_to_go():
    refused = {"approve": {"allowed": False}, "deny": {"allowed": False}}
    person = Person("allow_once", _item(decide=refused))
    await person.shown()
    [card] = person.told
    assert person.asked == [] and len(person.sent) == 1
    assert "approvals page" in card.content[0].content.text
    # Only who decides reads the content of the call.
    assert "salary" not in card.model_dump_json()


@pytest.mark.parametrize("stops", [1, 3])
async def test_a_decision_that_has_begun_runs_to_its_end(stops):
    """The run sees the approval, or a stop comes, while the decision is on its way."""
    begun, may_end = asyncio.Event(), asyncio.Event()
    closed: list[str] = []

    class Slow(Person):
        async def ask(self, op: str, params: dict[str, Any]) -> dict[str, Any]:
            answer = await super().ask(op, params)
            if op == "approvals.decide":
                begun.set()  # The decision is stored; its entry is still open.
                await may_end.wait()
                closed.append(op)
            return answer

    person = Slow("allow_once", _item())
    shown = asyncio.create_task(person.shown())
    await begun.wait()
    for _ in range(stops):
        shown.cancel()
        await asyncio.sleep(0)
    assert not shown.done() and closed == []
    may_end.set()
    with pytest.raises(asyncio.CancelledError):
        await shown
    assert closed == ["approvals.decide"]


async def test_a_question_that_is_only_shown_closes_at_once():
    class Reads(Person):
        async def ask_person(self, session: str, *question: Any) -> str | None:
            begun.set()
            return str(await asyncio.Event().wait())

    begun, person = asyncio.Event(), Reads(None, _item())
    shown = asyncio.create_task(person.shown())
    await begun.wait()
    shown.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asyncio.wait_for(shown, 1)
    assert [op for op, *_ in person.sent] == ["approvals.get"]
