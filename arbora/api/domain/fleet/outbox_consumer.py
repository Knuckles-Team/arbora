"""Scheduled consumers of engine outbox topics (ARBORA-OPS-R855.3.1, R918.6).

The engine owns the outbox and its cursor: a consumer pulls leases for its
topic, handles each event and acknowledges it. A handler that raises, or a
notice that does not leave, leaves the lease unacknowledged, so the event comes
back from the outbox and nothing is lost. Arbora keeps no subscription table
and no state of its own beyond the engine's per-consumer cursor.
"""

from __future__ import annotations

import json
import logging
import threading
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import msgpack

from arbora.api.ops.engine_calls import decode
from arbora.messaging.action_dispatch import (
    NotificationSpec,
    Notifier,
    send_notification,
)
from arbora.security.error_surface import carry_errors

__all__ = [
    "NoticeFailed",
    "OutboxConsumer",
    "OutboxRunner",
    "tick",
    "OutboxEvent",
    "TRUST_FLAG_TOPIC",
    "consume_topic",
    "notify_each",
    "trust_flag_handler",
]

logger = logging.getLogger(__name__)

TRUST_FLAG_TOPIC = "catalog.trust_flag"

#: ``send(method, params)`` reaches the engine as the bound service client.
Send = Callable[[str, dict[str, Any]], Awaitable[Any]]
Handler = Callable[["OutboxEvent"], Awaitable[None]]


class NoticeFailed(RuntimeError):
    """A notice did not leave; the event stays in the outbox for a retry."""


class OutboxEvent:
    """One decoded outbox record."""

    __slots__ = ("headers", "key", "payload", "topic")

    def __init__(
        self,
        topic: str,
        key: str,
        headers: Mapping[str, str],
        payload: Mapping[str, Any],
    ) -> None:
        self.topic, self.key = topic, key
        self.headers, self.payload = dict(headers), dict(payload)


def _payload(raw: Any) -> dict[str, Any]:
    data = bytes(raw) if isinstance(raw, (bytes, bytearray, list, tuple)) else raw
    if isinstance(data, str):
        data = data.encode()
    if not isinstance(data, bytes):
        raise ValueError("outbox payload is not bytes")
    try:
        value = json.loads(data)
    except ValueError:
        value = msgpack.unpackb(data, raw=False)
    if not isinstance(value, dict):
        raise ValueError("outbox payload is not an object")
    return value


def _event(lease: Mapping[str, Any]) -> OutboxEvent:
    intent = lease["record"]["intent"]
    return OutboxEvent(
        str(intent["topic"]),
        str(intent["key"]),
        intent.get("headers") or {},
        _payload(intent["payload"]),
    )


def _require_pull_served() -> None:
    """Refuse ``UNAVAILABLE`` naming the outbox shape the pinned engine lacks."""


async def consume_topic(
    send: Send,
    *,
    graph: str,
    consumer: str,
    topic: str,
    handle: Handler,
    limit: int = 50,
) -> int:
    """Pull one batch of ``topic``, handle each event, acknowledge the handled.

    Returns the number acknowledged. Refuses ``UNAVAILABLE`` while the pinned
    engine release does not serve outbox pull and acknowledge. A handler failure
    stops the batch at that event: the earlier events stay acknowledged and the
    failed one is pulled again.
    """
    _require_pull_served()
    target = {"target": "graph", "graph": graph}
    pulled = decode(
        await send(
            "MutationOutbox",
            {
                "op": {
                    "op": "pull",
                    "consumer": consumer,
                    "limit": limit,
                    "target": target,
                    "topics": [topic],
                }
            },
        )
    )
    acknowledged = 0
    for lease in (pulled or {}).get("leases") or ():
        try:
            await handle(_event(lease))
        except NoticeFailed:
            break
        await send(
            "MutationOutbox",
            {
                "op": {
                    "op": "ack",
                    "consumer": consumer,
                    "lease": lease,
                    "target": target,
                }
            },
        )
        acknowledged += 1
    return acknowledged


@dataclass(frozen=True, slots=True)
class OutboxConsumer:
    """One topic, the engine consumer name that holds its cursor, and its handler."""

    topic: str
    consumer: str
    handle: Handler
    #: The readiness detail key reported once the engine does not serve ``topic``.
    unavailable_key: str = ""


def _not_served(error: Exception) -> bool:
    """Whether the engine refused the pull because it does not serve the topic."""
    return getattr(error, "code", None) == "ACCESS_DENIED"


async def tick(
    consumers: Sequence[OutboxConsumer],
    send: Send,
    *,
    graph: str,
    unavailable: dict[str, str] | None = None,
) -> dict[str, int]:
    """Run every consumer once; a consumer the engine cannot serve yet counts zero.

    A topic the engine refuses to serve (``ACCESS_DENIED`` on the pull) is recorded
    in ``unavailable`` under its readiness key, logged once at info and not pulled
    again by this process: the engine's answer, not a retry, is the served-topic list.
    """
    from arbora.api.invoke.pipeline import OperationRefused

    skipped = unavailable if unavailable is not None else {}
    done: dict[str, int] = {}
    for item in consumers:
        if item.topic in skipped.values() or item.unavailable_key in skipped:
            done[item.topic] = 0
            continue
        try:
            done[item.topic] = await consume_topic(
                send,
                graph=graph,
                consumer=item.consumer,
                topic=item.topic,
                handle=item.handle,
            )
        except OperationRefused as refused:
            if refused.code != "UNAVAILABLE":
                raise
            done[item.topic] = 0
        except Exception as error:
            if not _not_served(error):
                raise
            key = item.unavailable_key or f"{item.topic}_unavailable"
            skipped[key] = item.topic
            done[item.topic] = 0
            logger.info(
                "outbox consumer %s: the engine does not serve topic %s; "
                "it is not pulled again (readiness: %s)",
                item.consumer,
                item.topic,
                key,
            )
    return done


async def _nothing() -> None:
    """The extra task until one is bound."""


class OutboxRunner:
    """The serving process's schedule for the outbox consumers (R855.3.1, R918.6).

    One daemon thread runs :func:`tick` on a private event loop every
    ``interval_s``. The engine holds each consumer cursor, so nothing is kept
    between ticks. A failed tick is logged by name and the next one retries;
    a stopped runner never ticks again. ``wait(seconds)`` blocks for the
    interval and returns True when the runner was stopped, so a test drives the
    schedule with a controlled clock instead of sleeping.
    """

    def __init__(
        self,
        consumers: Sequence[OutboxConsumer],
        send: Send,
        *,
        graph: str,
        interval_s: float,
        wait: Callable[[float], bool] | None = None,
    ) -> None:
        self._consumers = tuple(consumers)
        self._send = send
        self._graph = graph
        self._interval_s = interval_s
        self._stop = threading.Event()
        self._wait = wait or self._stop.wait
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self.last: dict[str, int] = {}
        #: One more task of each tick, bound once the approval check exists.
        self.also: Callable[[], Awaitable[Any]] = _nothing
        #: ``readiness key -> topic`` of every topic the engine does not serve.
        self.unavailable: dict[str, str] = {}

    def probe(self, _session: Any = None) -> dict[str, Any]:
        """The ``outbox_consumers`` readiness check; an unserved topic is informational."""
        detail = {key: True for key in sorted(self.unavailable)}
        if detail:
            return {
                "name": "outbox_consumers",
                "status": "degraded",
                "reason": "an outbox topic is not served by the engine",
                "detail": detail,
            }
        return {"name": "outbox_consumers", "status": "ok"}

    async def run_once(self) -> dict[str, int]:
        """One tick of every consumer; an engine failure is logged, never raised."""
        try:
            self.last = await tick(
                self._consumers,
                self._send,
                graph=self._graph,
                unavailable=self.unavailable,
            )
        except Exception:  # the next tick retries the same events
            logger.exception("outbox consumers: tick failed; the events stay queued")
        await self._run_also()
        return self.last

    async def _run_also(self) -> None:
        try:
            await self.also()
        except Exception:  # the next tick tries again
            logger.warning("outbox consumers: the extra task failed", exc_info=True)

    def _loop(self) -> None:
        import asyncio

        while not self._stop.is_set():
            asyncio.run(self.run_once())
            if self._wait(self._interval_s):
                return

    def start(self) -> bool:
        """Start the schedule once; False when it already runs or was stopped."""
        with self._lock:
            if self._thread is not None or self._stop.is_set():
                return False
            self._thread = threading.Thread(
                target=carry_errors(self._loop),
                name="arbora-outbox-consumers",
                daemon=True,
            )
            self._thread.start()
            return True

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=30)


def notify_each(
    notifier: Notifier, recipients: list[str], message: str, *, channel: str = "default"
) -> int:
    """Send one notice to each distinct recipient; raise if any did not leave."""
    failed = 0
    sent = 0
    for recipient in sorted(set(recipients)):
        record = send_notification(
            NotificationSpec(channel=channel, recipient=recipient), message, notifier
        )
        if record.get("error"):
            failed += 1
        else:
            sent += 1
    if failed:
        raise NoticeFailed(f"{failed} notice(s) did not leave")
    return sent


#: UQL for the principals whose stored query reads one asset.
READERS_UQL = (
    "MATCH (q:StoredQuery) WHERE q.text CONTAINS $asset RETURN q.author AS principal"
)


def trust_flag_handler(send: Send, notifier: Notifier) -> Handler:
    """Notify every principal whose stored query reads a warned or deprecated asset."""

    async def handle(event: OutboxEvent) -> None:
        asset = event.payload.get("asset")
        flag = event.payload.get("flag")
        if not isinstance(asset, str) or not asset:
            return
        answer = decode(
            await send(
                "Uql", {"text": READERS_UQL, "params": {"asset": {"Str": asset}}}
            )
        )
        rows = (answer or {}).get("rows") or ()
        principals = [
            str(row["principal"])
            for row in rows
            if isinstance(row, Mapping) and row.get("principal")
        ]
        notify_each(
            notifier,
            principals,
            f"Asset {asset} was flagged {flag}; a stored query of yours reads it.",
        )

    return handle
