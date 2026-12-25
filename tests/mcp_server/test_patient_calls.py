"""A run waits by itself when arbora asks it to come again (ARBORA-A2A-R038.3)."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

import pytest
from meristem.graph.run_clock import RunClock

from arbora.api.errors import to_envelope
from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.tool_work import current_tool_work, tool_scope
from arbora.fleet.asked_calls import BEING_READ
from arbora.mcp_server import patient_calls, runtime

pytestmark = pytest.mark.spec("ARBORA-A2A-R038.3")

ANSWER = {"ok": True, "result": "an answer"}


def _refused(reason: str = BEING_READ["reason"], **details: Any) -> dict[str, Any]:
    refusal = OperationRefused("UNAVAILABLE", {"reason": reason, **details})
    _, told = to_envelope(refusal, request_id="r", op="fleet.call", registry_digest="d")
    return {"ok": False, "error": told["error"]}


class _Door:
    """The verb of arbora: it gives these answers, the last one again and again."""

    def __init__(self, *answers: Any) -> None:
        self.answers, self.asked = list(answers), []

    async def __call__(self, **asked: Any) -> Any:
        self.asked.append(asked)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


@pytest.fixture
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The pauses that were asked for; none of them takes time."""
    taken: list[float] = []
    sleep = asyncio.sleep

    async def pause(seconds: float) -> None:
        taken.append(seconds)
        await sleep(0)

    monkeypatch.setattr(patient_calls.asyncio, "sleep", pause)
    return taken


async def _call(door: _Door, **asked: Any) -> Any:
    return await runtime._call_native_intent("ask", door, "run-1", asked)


async def test_a_run_waits_and_the_model_gets_the_answer(pauses: list[float]) -> None:
    door = _Door(
        _refused(retry_after_s=3),
        _refused("release_is_being_checked", retry_after_s=5),
        _refused("changed_while_it_was_checked"),
        ANSWER,
    )
    assert await _call(door, op="fleet.call") == ANSWER
    assert pauses == [3.0, 5.0, 1.0]
    assert len(door.asked) == 4


async def test_the_tries_have_an_end_and_the_model_gets_the_refusal(
    pauses: list[float],
) -> None:
    door = _Door(_refused())
    answer = await _call(door, op="fleet.call")
    assert answer["error"]["details"]["reason"] == "connector_is_being_read"
    assert len(door.asked) == patient_calls.MOST_TRIES + 1


async def test_a_pause_beyond_the_time_is_not_begun(pauses: list[float]) -> None:
    door = _Door(_refused(retry_after_s=61))
    assert (await _call(door, op="fleet.call"))["ok"] is False
    assert (pauses, len(door.asked)) == ([], 1)


def _of_a_connector() -> dict[str, Any]:
    answer = _refused()
    return {**answer, "error": {**answer["error"], "source": "fleet"}}


@pytest.mark.parametrize(
    "answer",
    [ANSWER, _refused("the_engine_is_away"), _of_a_connector(), "text", None],
    ids=["an answer", "another reason", "a connector says so", "text", "nothing"],
)
async def test_nothing_else_is_repeated(answer: Any, pauses: list[float]) -> None:
    door = _Door(answer)
    assert await _call(door, op="fleet.call") == answer
    assert len(door.asked) == 1


async def test_each_try_has_a_key_of_its_own(pauses: list[float]) -> None:
    door = _Door(_refused(), _refused(), ANSWER)
    await _call(door, op="fleet.call", idempotency_key="mine")
    assert [one["idempotency_key"] for one in door.asked] == [
        "mine",
        "mine:1",
        "mine:2",
    ]


async def test_a_call_with_an_approved_plan_is_left_to_the_model(
    pauses: list[float],
) -> None:
    door = _Door(_refused())
    await _call(door, op="fleet.call", plan_ref="plan-1", execute=True)
    assert len(door.asked) == 1


async def test_a_run_that_may_not_act_any_more_sends_no_second_try(
    pauses: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    rights = iter([None])

    async def required() -> None:
        if next(rights, "gone") == "gone":
            raise PermissionError("the run was stopped")

    monkeypatch.setattr("arbora.agent_runs.require_run_effect", required)
    door = _Door(_refused())
    with pytest.raises(PermissionError):
        await _call(door, op="fleet.call")
    assert len(door.asked) == 1


async def test_the_pause_is_no_work_of_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(patient_calls, "_PAUSE_S", 0.2)
    clock = RunClock(tool_scope=tool_scope)
    refusal: Mapping[str, Any] = _refused()
    async with clock.limited(asyncio.timeout(0.1)):
        with clock.tool():
            assert await _call(_Door(refusal, ANSWER), op="fleet.call") == ANSWER
    assert clock.held_s >= 0.2


async def test_parallel_tools_do_not_see_each_other() -> None:
    clock, seen = RunClock(tool_scope=tool_scope), []

    async def tool() -> None:
        with clock.tool():
            before = current_tool_work()
            await asyncio.sleep(0)
            seen.append(before is current_tool_work())
            seen.append(before)

    async with clock.limited(asyncio.timeout(5)):
        await asyncio.gather(tool(), tool())
    assert (seen[0], seen[2]) == (True, True)
    assert seen[1] is not seen[3]
    assert current_tool_work() is None
