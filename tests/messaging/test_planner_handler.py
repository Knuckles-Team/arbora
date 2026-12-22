"""The default inbound handler: filter, loop delivery, commands, one reply per burst."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.messaging import planner_handler
from arbora.messaging.host_ports import bind_host_ports
from arbora.messaging.models import EventType, InboundEvent, Message
from arbora.messaging.sender_identity import SenderSession
from arbora.messaging.service import MessagingService

from ._fakes import FakeMessagingBackend

pytestmark = pytest.mark.asyncio


class _Service:
    config = RuntimeConfig()

    def __init__(self, waiting: bool = False) -> None:
        self.waiting = waiting

    def _resolve_engine(self) -> str:
        return "engine"

    def deliver_reply(self, *_args: Any) -> bool:
        return self.waiting


def _event(text: str, kind: EventType = EventType.MESSAGE) -> InboundEvent:
    message = Message(id="m1", content=text, channel_id="42", platform="telegram")
    return InboundEvent(
        event_type=kind,
        platform="telegram",
        channel_id="42",
        user_id="7",
        message=message,
        content=text,
    )


@pytest.fixture
def turns(monkeypatch) -> list[tuple[Any, str, str]]:
    seen: list[tuple[Any, str, str]] = []

    async def turn(engine: Any, text: str, *, session: str) -> str:
        seen.append((engine, text, session))
        return f"re: {text}"

    bind_host_ports(turn_handler=turn)
    return seen


async def _handler(monkeypatch, timer, *, waiting: bool = False):
    # The sender of every test event is admitted (ARBORA-MESSAGING-R007).
    monkeypatch.setenv("MESSAGING_ALLOWED_SENDERS", "telegram:7")
    # Each admitted sender runs under its own principal (ARBORA-MESSAGING-R007.1).
    monkeypatch.setenv("MESSAGING_SENDER_PRINCIPALS", '{"telegram:7": "principal-7"}')
    monkeypatch.setattr(
        "arbora.messaging.sender_identity._exchange_for_principal",
        lambda principal, config, delegation: f"token-for-{principal}",
    )
    monkeypatch.setattr(
        MessagingService, "instance", lambda _engine=None: _Service(waiting)
    )
    return await planner_handler.create_planner_handler(
        clock=timer.clock, sleep=timer.sleep
    )


async def test_burst_becomes_one_turn_and_one_threaded_reply(
    monkeypatch, timer, turns
) -> None:
    handler = await _handler(monkeypatch, timer)
    backend = FakeMessagingBackend()
    await handler(_event("hello"), backend)
    await handler(_event("again"), backend)
    await timer.advance(3.0)
    assert turns == [
        (
            "engine",
            "hello\nagain",
            SenderSession(
                "principal-7", "token-for-principal-7", "messaging:telegram:7"
            ),
        )
    ]
    assert backend.replies == [("42", "m1", "re: hello\nagain")]


@pytest.mark.parametrize(
    ("event", "waiting", "replies"),
    [
        (_event("hi", EventType.REACTION_ADD), False, []),
        (_event(""), False, []),
        (_event("an answer"), True, []),
        (_event("/skill deploy"), False, [("42", "m1", "re: /skill deploy")]),
    ],
    ids=["not-a-message", "empty", "goal-loop-answer", "agent-command-falls-through"],
)
async def test_events_that_do_not_start_a_turn(
    monkeypatch, timer, turns, event, waiting, replies
) -> None:
    handler = await _handler(monkeypatch, timer, waiting=waiting)
    backend = FakeMessagingBackend()
    await handler(event, backend)
    await timer.advance(3.0)
    assert backend.replies == replies


async def test_builtin_command_is_answered_without_a_turn(
    monkeypatch, timer, turns
) -> None:
    handler = await _handler(monkeypatch, timer)
    backend = FakeMessagingBackend()
    await handler(_event("/help"), backend)
    await timer.advance(3.0)
    assert turns == []
    assert backend.replies[0][2].startswith("I'm your")


async def test_no_bound_turn_handler_says_that_no_agent_runs_here(
    monkeypatch, timer
) -> None:
    handler = await _handler(monkeypatch, timer)
    backend = FakeMessagingBackend()
    await handler(_event("hello"), backend)
    await timer.advance(3.0)
    assert [reply[2] for reply in backend.replies] == [planner_handler.NO_AGENT]


async def test_an_unlisted_sender_gets_silence_without_a_turn_handler(
    monkeypatch, timer
) -> None:
    handler = await _handler(monkeypatch, timer)
    monkeypatch.setenv("MESSAGING_ALLOWED_SENDERS", "telegram:8")
    backend = FakeMessagingBackend()
    await handler(_event("hello"), backend)
    await timer.advance(3.0)
    assert backend.replies == [] and backend.sent == []


async def test_two_senders_in_one_window_give_two_turns_with_their_own_session(
    turns, monkeypatch, timer
) -> None:
    handler = await _handler(monkeypatch, timer)
    monkeypatch.setenv("MESSAGING_ALLOWED_SENDERS", "telegram:7,telegram:8")
    monkeypatch.setenv(
        "MESSAGING_SENDER_PRINCIPALS",
        '{"telegram:7": "principal-7", "telegram:8": "principal-8"}',
    )
    backend = FakeMessagingBackend()
    await handler(_event("delete it"), backend)
    await handler(_event("ok").model_copy(update={"user_id": "8"}), backend)
    await timer.advance(3.0)
    ran = {(text, session.principal) for _engine, text, session in turns}
    assert ran == {("delete it", "principal-7"), ("ok", "principal-8")}


async def test_a_burst_of_several_senders_runs_no_turn(turns, monkeypatch) -> None:
    backend = FakeMessagingBackend()
    other = _event("ok").model_copy(update={"user_id": "8"})
    items = [
        {"event": event, "backend": backend, "content": "x"}
        for event in (_event("delete it"), other)
    ]
    await planner_handler._burst_responder(_Service(False))("k", items)
    assert turns == [] and backend.replies == [] and backend.sent == []
