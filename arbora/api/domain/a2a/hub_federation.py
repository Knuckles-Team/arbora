"""Hub federation: forward a topic message group to a registered peer (ARBORA-A2A-R024).

The server reads a message group from the engine stream of a topic (``StreamRead``),
forwards it to a peer hub and appends the reply to the same topic (``StreamPublish``).
The peer comes from the tenant's peer registry (``ARBORA-A2A-R001.7``). The forwarding
scope is the intersection of the caller's topic scope and the peer's registered scope:
a peer registered wider than the caller is refused ``FEDERATION_SCOPE_WIDER``. The
transport and its retries are arbora's; the engine stores only the topic log. The only
engine write is the one ``StreamPublish`` of the reply.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from types import MappingProxyType
from typing import Any, Protocol

logger = logging.getLogger(__name__)

__all__ = [
    "FEDERATION_SCOPE_WIDER",
    "FederationRefused",
    "HubFederation",
    "PeerTransport",
    "topic_stream",
]

FEDERATION_SCOPE_WIDER = "FEDERATION_SCOPE_WIDER"
_MAX_GROUP = 200
_NO_DETAILS: Mapping[str, Any] = MappingProxyType({})

#: ``send(method, params, idempotency_key)`` returns the engine payload.
EngineSend = Callable[[str, dict[str, Any], str | None], Awaitable[Any]]


class FederationRefused(Exception):
    """One closed refusal code; the topic does not hold every reply.

    With ``INDETERMINATE`` the peer may have run a message. ``details`` name the first
    message without an answer and how many were answered before it; with
    ``effect_applied`` the peer answered them all, and that reply was not appended.
    """

    def __init__(self, code: str, details: Mapping[str, Any] = _NO_DETAILS) -> None:
        super().__init__(code)
        self.code = code
        self.details = dict(details)


class PeerTransport(Protocol):
    """The peer-facing transport: arbora owns it and its retries.

    ``message_ids`` name the messages in their order; an id stays the same on every
    attempt to send its message.
    """

    async def forward(
        self,
        peer: Mapping[str, Any],
        messages: Sequence[bytes],
        message_ids: Sequence[str],
    ) -> Sequence[bytes]: ...


def topic_stream(tenant: str, topic: str) -> str:
    """The engine stream of one tenant's topic."""
    return f"topic.{tenant}.{topic}"


def _new_message_ids(count: int) -> list[str]:
    return [str(uuid.uuid4()) for _message in range(count)]


def _payloads(rows: Any) -> Any:
    return getattr(rows, "payload", rows)


def _covers(scope: Sequence[str], topic: str) -> bool:
    return any(topic == prefix or topic.startswith(prefix + ".") for prefix in scope)


class HubFederation:
    """Read a group, forward it to one peer and append the peer's reply."""

    def __init__(
        self,
        send: EngineSend,
        peers: Callable[[str, str], Mapping[str, Any] | None],
        transport: PeerTransport | None,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._send = send
        self._peers = peers
        self._transport = transport
        self._clock = clock

    def _check_scope(
        self, peer: Mapping[str, Any] | None, caller_scope: Sequence[str], topic: str
    ) -> Mapping[str, Any]:
        if peer is None:
            # A foreign tenant's peer answers exactly like an absent one.
            raise FederationRefused("PEER_UNKNOWN")
        peer_scope = list(peer.get("topic_scope", ()))
        if any(not _covers(caller_scope, prefix) for prefix in peer_scope):
            raise FederationRefused(FEDERATION_SCOPE_WIDER)
        if not (_covers(caller_scope, topic) and _covers(peer_scope, topic)):
            raise FederationRefused("TOPIC_NOT_IN_SCOPE")
        return peer

    async def forward(
        self,
        *,
        tenant: str,
        peer_name: str,
        topic: str,
        caller_scope: Sequence[str],
        from_offset: int = 0,
        limit: int = _MAX_GROUP,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        peer = self._check_scope(self._peers(tenant, peer_name), caller_scope, topic)
        if self._transport is None:
            raise FederationRefused("TRANSPORT_UNAVAILABLE")
        stream = topic_stream(tenant, topic)
        rows = await self._send(
            "StreamRead",
            {
                "stream": stream,
                "from_offset": from_offset,
                "max": max(1, min(limit, _MAX_GROUP)),
            },
            None,
        )
        group = [bytes(payload) for _offset, payload in _payloads(rows)]
        if not group:
            return {"forwarded": 0, "replies": 0}
        message_ids = _new_message_ids(len(group))
        replies = await self._transport.forward(peer, group, message_ids)
        await self._append(stream, replies, message_ids, idempotency_key)
        return {"forwarded": len(group), "replies": len(replies)}

    async def _append(
        self,
        stream: str,
        replies: Sequence[bytes],
        message_ids: Sequence[str],
        idempotency_key: str | None,
    ) -> None:
        for index, reply in enumerate(replies):
            # One key per reply: each reply is appended at most once.
            key = None if idempotency_key is None else f"{idempotency_key}:{index}"
            row = {
                "stream": stream,
                "payload": bytes(reply),
                "now_ms": int(self._clock() * 1000),
            }
            details = {"message_id": message_ids[index], "answered": len(replies)}
            await self._append_one(row, key, details)

    async def _append_one(
        self, row: dict[str, Any], key: str | None, details: Mapping[str, Any]
    ) -> None:
        try:
            await self._send("StreamPublish", row, key)
        except Exception as exc:
            # The peer ran every message, so this is no ordinary failure.
            logger.warning(
                "the reply to message %s was not appended: %s",
                details["message_id"],
                getattr(exc, "code", type(exc).__name__),
                exc_info=True,
            )
            raise FederationRefused(
                "INDETERMINATE", {**details, "effect_applied": True}
            ) from exc
