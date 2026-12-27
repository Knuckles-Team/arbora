"""What a no, and many questions, mean for one run (ARBORA-PTE-R005.2)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a.run_waits import RunWaits, WaitingPlaces
from arbora.agent_runs import RUN_STOP, native_run_scope
from arbora.api.invoke.asked_questions import QuestionState
from arbora.api.invoke.plan_refusals import approval_id_for
from arbora.core.run_bounds import ProgramLimits
from arbora.core.run_end import RunEnd, RunEnded
from arbora.mcp_server import cut_off_calls, runtime, step_approval
from arbora.work_items import REFUSED_KEY, WAITS_KEY
from tests.test_native_run_scope import CLAIM, SESSION

pytestmark = pytest.mark.spec("ARBORA-PTE-R005.2")

DELETE = {"op": "fleet.call", "params": {"server": "s", "tool": "wipe"}}
OTHER = {"op": "fleet.call", "params": {"server": "s", "tool": "drop"}}
DONE = {"ok": True}


class Door:
    """Asks for each call that has no plan."""

    def __init__(self) -> None:
        self.asked: list[dict[str, Any]] = []

    async def __call__(self, **asked: Any) -> Any:
        self.asked.append(asked)
        if asked.get("plan_ref"):
            return DONE
        plan = f"arbora_plan:{len(self.asked)}"
        details = {"approval_id": approval_id_for(plan), "plan_ref": plan}
        code = "CONFIRMATION_REQUIRED"
        error = {"code": code, "source": "arbora", "details": details}
        return {"ok": False, "error": error}


class Run:
    """One run whose person always gives ``word``; its record is ``kept``."""

    def __init__(
        self, word: QuestionState, kept: dict[str, Any] | None = None, **limits: Any
    ) -> None:
        self.door, self.word = Door(), word
        self.claim: Any = CLAIM
        self.kept: dict[str, Any] = kept or {}
        self.waits = RunWaits(
            self._publish,
            task_id="t",
            context_id="c",
            limits=ProgramLimits(**limits),
            places=WaitingPlaces(),
            kept=self.kept.get(WAITS_KEY, {}),
            refused=self.kept.get(REFUSED_KEY, {}),
            parks=True,
        )

    async def _publish(self, _event: Any, notes: Any) -> None:
        self.kept.update({key: dict(value) for key, value in notes.items()})

    async def state(self, *_asked: str) -> QuestionState:
        return self.word

    def scope(self) -> Any:
        return native_run_scope(
            run_id="run",
            task_id="t",
            context_id="c",
            work_item_id="work",
            session=SESSION,
            claim=self.claim,
            history=SimpleNamespace(questions=self),
            waits=self.waits,
        )

    async def call(self, asked: dict[str, Any]) -> Any:
        with self.scope():
            return await runtime._call_native_intent("act", self.door, "run", asked)


def _code(answer: Any) -> str:
    return str(answer["error"]["code"])


async def test_a_no_is_not_asked_again() -> None:
    run = Run(QuestionState.DENIED)
    # Another key, or an argument that says nothing, is not another act.
    again = {**DELETE, "idempotency_key": "new", "execute": True}
    answers = [await run.call(asked) for asked in (DELETE, DELETE, again)]
    assert [_code(one) for one in answers] == ["APPROVAL_DENIED"] * 3
    assert len(run.door.asked) == 1
    # Something else is another question.
    assert _code(await run.call(OTHER)) == "APPROVAL_DENIED"
    assert len(run.door.asked) == 2


async def test_a_yes_covers_one_call_and_the_next_one_is_asked() -> None:
    run = Run(QuestionState.APPROVED)
    assert [await run.call(DELETE), await run.call(DELETE)] == [DONE, DONE]
    assert [bool(one.get("plan_ref")) for one in run.door.asked] == [False, True] * 2


async def test_a_restart_keeps_the_no() -> None:
    first = Run(QuestionState.DENIED)
    await first.call(DELETE)
    assert first.kept[WAITS_KEY] == {}
    later = Run(QuestionState.APPROVED, first.kept)
    assert _code(await later.call(DELETE)) == "APPROVAL_DENIED"
    assert later.door.asked == []


async def test_a_no_that_came_while_the_run_was_put_aside_is_kept_too() -> None:
    from meristem.host_ports import CutOffCall

    run = Run(QuestionState.DENIED)
    await run.waits.begun("action_approval:one", "act", DELETE)

    async def never(*_call: Any) -> Any:
        raise AssertionError("nothing may be sent")

    with run.scope():
        ended = await cut_off_calls.CutOff(never, step_approval.current_run)(
            CutOffCall("run", "c__1", "act", DELETE, waited=True)
        )
    assert ended.state == "refused"
    assert _code(await run.call(DELETE)) == "APPROVAL_DENIED"
    assert run.door.asked == []


async def test_a_run_with_too_many_questions_ends_by_name() -> None:
    run = Run(QuestionState.DENIED, questions=2)
    for name in ("a", "b"):
        await run.call({"op": "fleet.call", "params": {"tool": name}})
    with pytest.raises(RunEnded) as ended:
        await run.call({"op": "fleet.call", "params": {"tool": "c"}})
    assert ended.value.reason is RunEnd.QUESTIONS_USED_UP


async def test_what_got_a_yes_does_not_count() -> None:
    run = Run(QuestionState.APPROVED, questions=1)
    for name in ("a", "b", "c"):
        asked = {"op": "fleet.call", "params": {"tool": name}}
        assert await run.call(asked) == DONE


class ByCall(Run):
    """The person answers each question with a word of its own, when it is there."""

    def __init__(self) -> None:
        super().__init__(QuestionState.OPEN)
        self.words: dict[str, QuestionState] = {}

    async def state(self, *asked: str) -> QuestionState:
        return self.words.get(asked[-1], QuestionState.OPEN)

    async def asks(self, count: int) -> list[str]:
        """The questions of the run, once there are ``count``."""
        async with asyncio.timeout(5):
            while len(self.kept.get(WAITS_KEY, {})) < count:
                await asyncio.sleep(0.01)
        return list(self.kept[WAITS_KEY])


@pytest.mark.spec("ARBORA-PTE-R005")
async def test_of_two_writes_side_by_side_only_the_held_one_waits() -> None:
    run = ByCall()
    held = asyncio.create_task(run.call(DELETE))
    [first] = await run.asks(1)
    other = asyncio.create_task(run.call(OTHER))
    second = next(one for one in await run.asks(2) if one != first)
    run.words[second] = QuestionState.APPROVED
    assert await asyncio.wait_for(other, 10) == DONE
    # The yes for one is no yes for the other.
    assert not held.done()
    assert list(run.kept[WAITS_KEY]) == [first]
    run.words[first] = QuestionState.DENIED
    assert _code(await asyncio.wait_for(held, 10)) == "APPROVAL_DENIED"
    sent = [one["plan_ref"] for one in run.door.asked if one.get("plan_ref")]
    assert [approval_id_for(plan) for plan in sent] == [second]


class Work(dict[str, Any]):
    """The claim of a person's run, whose right and lease are asked before each effect."""

    def __init__(self) -> None:
        super().__init__(CLAIM)
        self.worker, self.lost = self, False

    async def effect(self) -> None:
        if self.lost:
            raise PermissionError("RIGHT_LOST")


@pytest.mark.spec("ARBORA-PTE-R005")
@pytest.mark.parametrize("reason", ["RUN_CANCELLED", "RIGHT_LOST"])
async def test_a_yes_after_a_stop_or_a_lost_right_carries_out_nothing(
    reason: str,
) -> None:
    run, stops = ByCall(), asyncio.Event()
    run.claim = work = Work()

    def asked_to_stop() -> None:
        if stops.is_set():
            raise PermissionError("RUN_CANCELLED")

    kept = RUN_STOP.set(asked_to_stop)
    try:
        held = asyncio.create_task(run.call(DELETE))
        [question] = await run.asks(1)
        if reason == "RIGHT_LOST":
            work.lost = True
        else:
            stops.set()
        run.words[question] = QuestionState.APPROVED
        with pytest.raises(PermissionError, match=reason):
            await asyncio.wait_for(held, 10)
    finally:
        RUN_STOP.reset(kept)
    assert [one for one in run.door.asked if one.get("plan_ref")] == []
