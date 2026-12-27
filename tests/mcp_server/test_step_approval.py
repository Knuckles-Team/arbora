"""The agent of a step waits for its person and goes on (ARBORA-A2A-R043.1)."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a.run_worker import RunWorkerRefused
from arbora.agent_runs import RUN_STOP
from arbora.api.invoke.asked_questions import QuestionState, plan_ref_of
from arbora.api.invoke.plan_refusals import approval_id_for
from arbora.mcp_server import runtime, step_approval
from tests._checked_agent import checked_agent
from tests.test_native_run_scope import scope

pytestmark = pytest.mark.spec("ARBORA-A2A-R043.1")

PLAN = "arbora_plan:one"
QUESTION = approval_id_for(PLAN)
HELD = {
    "ok": False,
    "error": {
        "code": "CONFIRMATION_REQUIRED",
        "source": "arbora",
        "details": {"approval_id": QUESTION, "plan_ref": PLAN},
    },
}
DONE = {"ok": True, "result": "restarted"}
CALL = {"op": "fleet.call", "params": {"server": "s", "tool": "restart"}}


class Door:
    def __init__(self) -> None:
        self.asked: list[dict[str, Any]] = []

    async def __call__(self, **asked: Any) -> Any:
        self.asked.append(asked)
        return DONE if asked.get("plan_ref") else HELD


class Questions:
    def __init__(self, *states: QuestionState | None) -> None:
        self.states = list(states)

    async def state(
        self, _tenant: str, _person: str, item: str, question: str
    ) -> QuestionState | None:
        assert (item, question) == ("work", QUESTION)
        return self.states.pop(0) if len(self.states) > 1 else self.states[0]


@pytest.fixture(autouse=True)
def quick(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(step_approval, "_FIRST_LOOK_S", 0.0)


async def call(
    door: Door,
    questions: Questions,
    events: list[Any],
    *,
    is_step: bool = True,
    asked: Any = CALL,
) -> Any:
    agent = replace(checked_agent("a"), is_step=is_step)
    history = SimpleNamespace(questions=questions)
    with scope(definition=agent, history=history):
        return await runtime._call_native_intent(
            "act", door, "run", asked, events.append
        )


async def test_the_approved_plan_is_sent_once_and_its_answer_goes_to_the_model() -> (
    None
):
    door = Door()
    events: list[Any] = []
    states = Questions(QuestionState.OPEN, QuestionState.OPEN, QuestionState.APPROVED)
    assert await call(door, states, events) == DONE
    assert door.asked == [
        CALL,
        {"op": "fleet.call", "plan_ref": plan_ref_of(QUESTION), "execute": True},
    ]
    noted = [(e["outcome"], e["approval_id"], e["answers"], e["tool"]) for e in events]
    assert noted == [
        ("asked", QUESTION, None, "restart"),
        ("ok", None, QUESTION, "restart"),
    ]


async def test_a_plan_that_the_call_asked_for_is_sent_with_the_same_word() -> None:
    """Without it arbora sees a call that needs no plan, and refuses the approved one."""
    door, asked = Door(), {**CALL, "require_plan": True}
    assert await call(door, Questions(QuestionState.APPROVED), [], asked=asked) == DONE
    assert [one["require_plan"] for one in door.asked] == [True, True]


@pytest.mark.parametrize(
    ("state", "code"),
    [
        (QuestionState.DENIED, "APPROVAL_DENIED"),
        (QuestionState.EXPIRED, "APPROVAL_EXPIRED"),
    ],
)
async def test_without_an_approval_nothing_is_sent(
    state: QuestionState, code: str
) -> None:
    door = Door()
    answer = await call(door, Questions(QuestionState.OPEN, state), [])
    assert (answer["ok"], answer["error"]["code"]) == (False, code)
    assert door.asked == [CALL]


@pytest.mark.parametrize("state", [QuestionState.SENT, None])
async def test_a_plan_that_is_not_free_is_never_sent(
    state: QuestionState | None,
) -> None:
    door = Door()
    assert await call(door, Questions(state), []) == HELD
    assert door.asked == [CALL]


async def test_a_run_of_its_own_does_not_wait() -> None:
    door = Door()
    states = Questions(QuestionState.APPROVED)
    assert await call(door, states, [], is_step=False) == HELD
    assert door.asked == [CALL]


async def test_a_stop_ends_the_wait() -> None:
    door = Door()
    working = asyncio.create_task(call(door, Questions(QuestionState.OPEN), []))
    await asyncio.sleep(0.05)
    working.cancel()
    with pytest.raises(asyncio.CancelledError):
        await working

    def stopped() -> None:
        raise RunWorkerRefused("RUN_CANCELLED")

    kept = RUN_STOP.set(stopped)
    try:
        with pytest.raises(RunWorkerRefused):
            await call(door, Questions(QuestionState.OPEN), [])
    finally:
        RUN_STOP.reset(kept)
