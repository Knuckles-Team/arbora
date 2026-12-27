"""The default inbound handler: one agent turn and one reply per burst.

For each inbound message the handler does these steps in order:

1. It ignores events that are not messages, and messages with neither text
   nor attachments. An admitted message's attachments go through the bound
   prompt normaliser (voice notes and audio become a transcript, ARBORA-OPS-R899.4);
   a typed modality refusal is answered in the channel and runs no turn.
2. It answers a word about the approval bypass (ARBORA-OPS-R918.29.7).
3. It gives the text to a waiting goal loop when that loop asked the question.
4. It answers a built-in command at once.
5. It collects a burst of one person's messages in one channel into one turn. It
   gives that turn to the bound turn handler and sends the reply as a thread reply.
   With no turn handler bound it says that no agent runs from a channel.

The served host binds no turn handler in this release: a turn would need the sender's
own verified session, and nothing here may run with the rights of the process.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from arbora.core.environment import read_env
from arbora.messaging.base import MessagingBackend
from arbora.messaging.bypass_words import bypass_reply
from arbora.messaging.coalescer import BurstCoalescer, Clock, Sleep
from arbora.messaging.commands import handle_command
from arbora.messaging.host_ports import host_ports
from arbora.messaging.models import EventType, InboundEvent
from arbora.messaging.sender_identity import SenderRefused, session_for_sender

__all__ = ["channel_session", "create_planner_handler", "sender_admitted"]

logger = logging.getLogger(__name__)

#: The answer to an admitted sender while the host binds no turn handler.
NO_AGENT = (
    "This version does not start an agent from a chat channel. "
    "Use the web interface or a terminal client instead."
)

InboundHandler = Callable[[InboundEvent, MessagingBackend], Awaitable[None]]


def sender_admitted(event: InboundEvent) -> bool:
    """Admit only senders the operator listed in ``MESSAGING_ALLOWED_SENDERS``.

    Entries are ``<platform>:<user id>``, comma separated. An empty list
    admits no one: a channel bot is reachable by anyone who finds it.
    """
    from scion_sdk.config import csv_values

    allowed = set(csv_values(read_env("MESSAGING_ALLOWED_SENDERS")))
    return bool(event.user_id) and f"{event.platform}:{event.user_id}" in allowed


def channel_session(platform: str, channel_id: str) -> str:
    """Return the one stable session key for a chat channel."""
    return f"messaging:{platform}:{channel_id}"


async def _send(backend: MessagingBackend, event: InboundEvent, text: str) -> None:
    message_id = getattr(event.message, "id", "") if event.message else ""
    try:
        if message_id:
            await backend.reply_to(event.channel_id, message_id, text)
        else:
            await backend.send_message(event.channel_id, text)
    except Exception as exc:  # one failed send must not stop intake
        logger.error("messaging reply send failed: %s", exc, exc_info=True)


def _one_sender(items: list[dict[str, Any]]) -> bool:
    return len({(str(i["event"].platform), i["event"].user_id) for i in items}) == 1


def _burst_responder(service: Any) -> Callable[[str, list[Any]], Awaitable[None]]:
    async def reply_to_burst(_key: str, items: list[dict[str, Any]]) -> None:
        event, backend = items[-1]["event"], items[-1]["backend"]
        combined = "\n".join(item["content"] for item in items)
        turn_handler = host_ports().turn_handler
        if turn_handler is None:
            return await _send(backend, event, NO_AGENT)
        try:
            sender = session_for_sender(
                str(event.platform),
                event.user_id,
                config=service.config,
                delegation=host_ports().delegation,
            )
        except SenderRefused as refusal:
            logger.warning("messaging: sender refused (%s); no turn run", refusal.code)
            return
        reply = await turn_handler(
            service._resolve_engine(),
            combined,
            session=sender,
        )
        if reply:
            await _send(backend, event, reply)

    async def reply_to_one_sender(key: str, items: list[dict[str, Any]]) -> None:
        if _one_sender(items):
            await reply_to_burst(key, items)
        else:
            logger.error("messaging: a burst mixed several senders; no turn run")

    return reply_to_one_sender


async def _with_attachments(
    event: InboundEvent, backend: MessagingBackend, content: str
) -> str:
    """The message with its attachments as text; empty when it was answered here.

    Without an agent nothing is read or stored: turning speech into text would run with
    the rights of the process for a message that nobody works on.
    """
    if host_ports().turn_handler is None:
        await _send(backend, event, NO_AGENT)
        return ""
    from arbora.messaging.media import normalize_inbound
    from arbora.modality.models import ModalityRefused

    try:
        return await normalize_inbound(event, host_ports().prompt_normalizer, content)
    except ModalityRefused as refusal:
        logger.warning("messaging: attachment refused: %s", refusal.code)
        await _send(backend, event, refusal.user_message())
        return ""


async def _ends_here(
    event: InboundEvent, backend: MessagingBackend, content: str
) -> bool:
    """Whether the sender may not write here, or wrote a word about the bypass.

    It comes before a waiting loop takes the text: ending the bypass works everywhere.
    """
    if not sender_admitted(event):
        logger.warning(
            "messaging: refused a message from an unlisted %s sender", event.platform
        )
        return True
    said = await bypass_reply(
        str(event.platform), event.user_id, content, host_ports().bypass
    )
    if said is None:
        return False
    await _send(backend, event, said)
    return True


async def create_planner_handler(
    knowledge_engine: Any = None,
    *,
    clock: Clock | None = None,
    sleep: Sleep | None = None,
) -> InboundHandler:
    """Return the default inbound handler bound to ``knowledge_engine``.

    ``MESSAGING_BURST_WINDOW_S`` and ``MESSAGING_BURST_MAX_S`` set the burst
    quiet window and the burst limit. ``clock`` and ``sleep`` replace the
    loop clock and ``asyncio.sleep`` for the burst timer.
    """
    from arbora.messaging.service import MessagingService

    service = MessagingService.instance(knowledge_engine)
    timers: dict[str, Any] = {"clock": clock}
    if sleep is not None:
        timers["sleep"] = sleep
    coalescer = BurstCoalescer(
        _burst_responder(service),
        window_s=float(read_env("MESSAGING_BURST_WINDOW_S")),
        max_wait_s=float(read_env("MESSAGING_BURST_MAX_S")),
        **timers,
    )

    async def planner_handler(event: InboundEvent, backend: MessagingBackend) -> None:
        if event.event_type != EventType.MESSAGE:
            return
        content = event.content or (event.message.content if event.message else "")
        has_attachments = bool(event.message and event.message.attachments)
        if not content and not has_attachments:
            return
        if await _ends_here(event, backend, content):
            return
        if has_attachments:
            content = await _with_attachments(event, backend, content)
            if not content:
                return
        if service.deliver_reply(str(event.platform), event.channel_id, content):
            return
        command_reply = await handle_command(content, service=service)
        if command_reply is not None:
            await _send(backend, event, command_reply)
            return
        await coalescer.submit(
            # One burst is one person's text: it runs with that person's rights only.
            f"{event.platform}:{event.channel_id}:{event.user_id}",
            {"event": event, "backend": backend, "content": content},
        )

    return planner_handler
