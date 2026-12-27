"""Takes the messages of the chat platforms in and hands them to arbora's host (R007.4).

A message is stored before the platform hears that it arrived, so a restart loses none.
Arbora works only in private chats. A group and an account that nobody linked get one
sentence, and that only now and then.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from arbora.core.environment import read_env
from arbora.messaging.base import MessagingBackend
from arbora.messaging.chat_text import NOT_PRIVATE, UNLINKED
from arbora.messaging.chat_turns import ChatTurn, Origin, key_of
from arbora.messaging.models import EventType, InboundEvent, SendOutcome

__all__ = ["ChatIntake", "send_to_chat", "sender_admitted", "turn_of"]

logger = logging.getLogger(__name__)

#: How often one chat hears the same sentence.
_SAID_AGAIN_S = 600.0
_FIRST_REST_S, _LONGEST_REST_S = 1.0, 60.0


def sender_admitted(event: InboundEvent) -> bool:
    """Whether the operator listed the sender in ``MESSAGING_ALLOWED_SENDERS``.

    It decides only where nobody signs in, so no person can link an account. Entries are
    ``<platform>:<user id>``, comma separated. An empty list admits nobody.
    """
    from scion_sdk.config import csv_values

    allowed = set(csv_values(read_env("MESSAGING_ALLOWED_SENDERS")))
    return bool(event.user_id) and f"{event.platform}:{event.user_id}" in allowed


def turn_of(event: InboundEvent) -> ChatTurn:
    message = event.message
    origin = Origin(
        str(event.platform), event.channel_id, event.user_id, event.thread_id
    )
    # A platform without message ids delivers each message once.
    message_id = (message.id if message else "") or uuid.uuid4().hex
    files = message.attachments if message else []
    return ChatTurn(
        key=key_of(origin, message_id),
        chat=origin.chat(),
        at_ms=time.time_ns() // 1_000_000,
        origin=origin,
        message_id=message_id,
        text=event.content or (message.content if message else ""),
        # The header can hold the token of the bot, so it is never stored.
        files=tuple(
            one.model_dump(mode="json", exclude={"auth_header"}) for one in files
        ),
    )


async def send_to_chat(service: Any, origin: Origin, text: str) -> SendOutcome:
    """Send one text to one chat, and say what is known about its end."""
    try:
        sent = await service.send(
            origin.platform,
            origin.channel_id,
            text,
            thread_id=origin.thread_id,
            source="messaging.chat",
            reason="the answer to a message of this chat",
            persist_outbound=False,
        )
    except Exception:
        logger.warning("nobody knows whether a chat got a text", exc_info=True)
        return SendOutcome.UNKNOWN
    outcome: SendOutcome = sent.outcome
    return outcome


class ChatIntake:
    """The one handler of every message that comes in from a chat platform."""

    def __init__(
        self,
        chats: Any,
        send: Callable[[Origin, str], Awaitable[SendOutcome]],
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._chats, self._send = chats, send
        self._sleep, self._clock = sleep, clock
        self._told: dict[str, float] = {}

    async def __call__(self, event: InboundEvent, backend: MessagingBackend) -> None:
        del backend
        if event.event_type != EventType.MESSAGE:
            return
        turn = turn_of(event)
        if not turn.text.strip() and not turn.files:
            return
        if event.private is not True:
            await self._tell(turn, NOT_PRIVATE)
        elif not self._chats.signed_in and not sender_admitted(event):
            logger.warning(
                "messaging: refused a message from an unlisted %s sender",
                event.platform,
            )
        elif not await self._stored(turn, event.user_name):
            await self._tell(turn, UNLINKED)

    async def _stored(self, turn: ChatTurn, name: str) -> bool:
        """Hand the message over; it is tried until it is stored."""
        rest = _FIRST_REST_S
        while True:
            try:
                return bool(await self._chats.take(turn, name))
            except Exception:
                logger.warning("a message of a chat is not stored yet", exc_info=True)
                await self._sleep(rest)
                rest = min(rest * 2, _LONGEST_REST_S)

    async def _tell(self, turn: ChatTurn, text: str) -> None:
        if turn.origin is None:
            return
        now, chat = self._clock(), f"{text}{turn.chat}"
        self._told = {
            one: at for one, at in self._told.items() if at > now - _SAID_AGAIN_S
        }
        if chat not in self._told:
            self._told[chat] = now
            await self._send(turn.origin, text)
