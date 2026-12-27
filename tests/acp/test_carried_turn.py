"""A turn goes from one connection of a place to the next (ARBORA-ACP-R001.11.18)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import acp
import pytest
from acp import schema
from meristem.host_ports import ClientCapabilityRefused

from arbora.acp.carried_turn import CarriedTurn, carried

pytestmark = pytest.mark.spec("ARBORA-ACP-R001.11.18")
DONE = schema.PromptResponse(stop_reason="end_turn")


class _Window:
    """One connection: an agent with its client, as the turn uses them."""

    def __init__(self, place: str = "desk") -> None:
        self.shown: list[Any] = []
        self.told: list[Any] = []
        self.signed = True
        self._client: Any = self
        session = SimpleNamespace(
            place=place, active=None, turn=None, output_bytes=0, read_secrets=False
        )
        self._sessions = {"s": session}

    def signed_in(self, _session_id: str) -> bool:
        return self.signed

    def _charge(self, session: Any, _update: Any, _id: str) -> None:
        session.output_bytes += 1

    def _missing(self, _id: str) -> acp.RequestError:
        return acp.RequestError(-32001, "elsewhere", {"reason": "elsewhere"})

    async def session_update(self, _id: str, update: Any) -> None:
        self.shown.append(update)

    async def ext_notification(self, method: str, params: Any) -> None:
        self.told.append((method, params))

    @property
    def text(self) -> str:
        return "".join(one.content.text for one in self.shown)


def _turn(window: Any) -> CarriedTurn:
    turn = window._sessions["s"].turn = CarriedTurn(window, "s")
    return turn


def _leave(window: _Window, turn: CarriedTurn) -> None:
    window._sessions.clear()
    turn.leave(lambda: None)


async def _until(true: Any) -> None:
    async with asyncio.timeout(5):
        while not true():
            await asyncio.sleep(0)


async def test_the_next_connection_reads_the_whole_turn_and_its_end():
    first, second, more = _Window(), _Window(), asyncio.Event()
    turn = _turn(first)

    async def work() -> Any:
        await turn.send(acp.update_agent_message_text("one "))
        await more.wait()
        await turn.send(acp.update_agent_message_text("three"))
        return DONE

    asked = asyncio.create_task(turn.run(work()))
    await _until(lambda: first.shown)
    _leave(first, turn)
    with pytest.raises(acp.RequestError):
        await asked
    await turn.send(acp.update_agent_message_text("two "))
    await turn.attach(second)
    assert second.text == "one two " and len(second.shown) == 1
    assert carried(second, "s") is turn and second._sessions["s"].active is turn.task
    more.set()
    await _until(lambda: second.told)
    assert (first.text, second.text) == ("one ", "one two three")
    ended = {"sessionId": "s", "stopReason": "end_turn"}
    assert second.told == [("session/turn_ended", ended)]
    assert second._sessions["s"].active is None


async def test_the_next_connection_reads_what_was_asked():
    first, second = _Window(), _Window()
    turn = first._sessions["s"].turn = CarriedTurn(first, "s", "fix it")
    working = asyncio.create_task(turn.run(asyncio.sleep(60, DONE)))
    await _until(lambda: turn.task)
    await turn.send(acp.update_agent_message_text("I look"))
    assert first.text == "I look", "it sent the message itself"
    _leave(first, turn)
    with pytest.raises(acp.RequestError):
        await working
    await turn.attach(second)
    kinds = [one.session_update for one in second.shown]
    assert kinds == ["user_message_chunk", "agent_message_chunk"]
    assert second.text == "fix itI look"
    await turn.let_go("s")


async def test_a_question_is_asked_again_and_a_change_is_not():
    first, second = _Window(), _Window()
    turn, asked_at = _turn(first), []

    async def step(agent: Any) -> str:
        asked_at.append(agent)
        if agent is first:
            await asyncio.Event().wait()
        return "yes"

    question = asyncio.create_task(turn.at_client(step, again=True))
    change = asyncio.create_task(turn.at_client(step, again=False))
    await _until(lambda: len(asked_at) == 2)
    _leave(first, turn)
    with pytest.raises(ClientCapabilityRefused) as unknown:
        await change
    assert unknown.value.reason == "outcome_unknown"
    assert not question.done()
    await turn.attach(second)
    assert await question == "yes" and asked_at == [first, first, second]


async def test_a_line_that_breaks_during_a_step_is_no_answer():
    first, second = _Window(), _Window()
    turn = _turn(first)

    async def step(agent: Any) -> str:
        if agent is first:
            raise ConnectionError("Connection closed")
        return "read"

    reading = asyncio.create_task(turn.at_client(step, again=True))
    await asyncio.sleep(0.01)
    _leave(first, turn)
    await turn.attach(second)
    assert await reading == "read"


async def test_who_never_comes_back_ends_the_wait_by_the_name_of_its_limit(monkeypatch):
    monkeypatch.setenv("ACP_SESSION_IDLE_SECONDS", "0.01")
    monkeypatch.setenv("ACP_PERSON_CHECK_SECONDS", "0.02")
    window = _Window()
    turn = _turn(window)
    _leave(window, turn)
    with pytest.raises(ClientCapabilityRefused) as away:
        await turn.present()
    assert away.value.reason == "client_disconnected"
    assert away.value.limit == "ACP_SESSION_IDLE_SECONDS"


async def test_a_run_that_may_not_go_on_does_not_wait_for_its_person(monkeypatch):
    async def stopped() -> None:
        raise PermissionError("PERSON_DISABLED")

    monkeypatch.setattr("arbora.acp.carried_turn.require_run_effect", stopped)
    window = _Window()
    turn = _turn(window)
    _leave(window, turn)
    with pytest.raises(PermissionError, match="PERSON_DISABLED"):
        await turn.present()


async def test_a_sign_in_that_is_over_waits_for_the_next_one():
    window = _Window()
    turn = _turn(window)
    window.signed = False
    here = asyncio.create_task(turn.present())
    await asyncio.sleep(0.05)
    assert not here.done()
    window.signed = True
    assert await asyncio.wait_for(here, 5) is window


async def test_a_session_without_a_place_ends_with_its_connection():
    window = _Window(place="")
    turn = _turn(window)

    async def work() -> Any:
        await asyncio.Event().wait()

    asked = asyncio.create_task(turn.run(work()))
    await _until(lambda: turn.task is not None)
    asked.cancel()
    await asyncio.gather(asked, return_exceptions=True)
    assert turn.task is not None and turn.task.cancelled()


async def test_another_place_ends_the_run():
    window = _Window()
    turn = _turn(window)

    async def work() -> Any:
        await asyncio.Event().wait()

    asked = asyncio.create_task(turn.run(work()))
    await _until(lambda: turn.task is not None)
    _leave(window, turn)
    await turn.let_go("s")
    assert turn.over
    await asyncio.gather(asked, return_exceptions=True)
