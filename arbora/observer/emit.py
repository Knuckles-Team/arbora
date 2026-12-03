"""One emit path with a bounded queue (ARBORA-OPS-R960.2).

Every producer calls :func:`emit` and nothing else. ``emit`` validates the event
against the ``ObserverAppend`` limits and offers it to a bounded queue of 4096.
A full queue drops the new event and counts it in
``arbora_observer_dropped_total{kind}``. ``emit`` never blocks and never raises
into its caller. One drain task (``arbora.observer.drain``) sends the queued
events to the engine in order.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Final

logger = logging.getLogger(__name__)

#: The queue bound.
QUEUE_SIZE: Final = 4096
#: The kinds Arbora appends. The engine itself appends ``query`` and ``decision``.
ARBORA_KINDS: Final = frozenset(
    {
        "admission",
        "release_gate",
        "ci_gate",
        "alert",
        "security_audit",
        "remediation",
        "evolution_proposal",
        "a2a_handoff",
        "sandbox",
    }
)
#: At most this many attributes, each a string.
MAX_ATTRS: Final = 16
_SECRET_WORDS: Final = ("secret", "token", "password", "credential")


def _ignore_drop(kind: str) -> None:
    """The default hook: a drop is not counted until a metric is bound."""


_drop_hook: Callable[[str], None] = _ignore_drop


def set_drop_hook(hook: Callable[[str], None]) -> None:
    """Count dropped events: the served composition binds the metric here."""
    global _drop_hook
    _drop_hook = hook


def dropped(kind: str) -> None:
    """Record one dropped event of ``kind``."""
    _drop_hook(kind)


class ObserverEventInvalid(ValueError):
    """The event breaks an ``ObserverAppend`` limit."""


@dataclass(frozen=True)
class ObserverEvent:
    """One event to append for ``tenant``."""

    tenant: str
    kind: str
    subject: str | None = None
    state: str | None = None
    refusal: str | None = None
    attrs: Mapping[str, str] = field(default_factory=dict)


def validate(event: ObserverEvent) -> None:
    """Refuse an event the engine would refuse."""
    if not event.tenant:
        raise ObserverEventInvalid("tenant is required")
    if event.kind not in ARBORA_KINDS:
        raise ObserverEventInvalid(f"kind {event.kind!r} is not appended by arbora")
    for name in ("subject", "state", "refusal"):
        value = getattr(event, name)
        if value is not None and (not isinstance(value, str) or not value):
            raise ObserverEventInvalid(f"{name} must be a non-empty string")
    if len(event.attrs) > MAX_ATTRS:
        raise ObserverEventInvalid(f"attrs hold at most {MAX_ATTRS} entries")
    for key, value in event.attrs.items():
        if not isinstance(key, str) or not isinstance(value, str):
            raise ObserverEventInvalid("attrs hold string entries")
        if any(word in key.lower() for word in _SECRET_WORDS):
            raise ObserverEventInvalid("attrs carry no secret-named key")


class EventQueue:
    """The bounded queue between the producers and the one drain task."""

    def __init__(self, size: int = QUEUE_SIZE) -> None:
        self._queue: asyncio.Queue[ObserverEvent] = asyncio.Queue(maxsize=size)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._lock = threading.Lock()

    def bind(self, loop: asyncio.AbstractEventLoop) -> None:
        """Name the loop the drain runs on; producers on other threads hop to it."""
        self._loop = loop

    def qsize(self) -> int:
        return self._queue.qsize()

    def offer(self, event: ObserverEvent) -> bool:
        """Queue one event without blocking; False when the queue is full."""
        loop = self._loop
        if loop is not None and loop.is_running() and not _on_loop(loop):
            loop.call_soon_threadsafe(self._put, event)
            return True
        return self._put(event)

    def _put(self, event: ObserverEvent) -> bool:
        with self._lock:
            try:
                self._queue.put_nowait(event)
            except asyncio.QueueFull:
                dropped(event.kind)
                return False
        return True

    async def get(self) -> ObserverEvent:
        return await self._queue.get()

    def get_nowait(self) -> ObserverEvent:
        """The next queued event; ``asyncio.QueueEmpty`` when none waits."""
        return self._queue.get_nowait()


def _on_loop(loop: asyncio.AbstractEventLoop) -> bool:
    try:
        return asyncio.get_running_loop() is loop
    except RuntimeError:
        return False


QUEUE: Final = EventQueue()


def emit(
    kind: str,
    subject: str | None = None,
    state: str | None = None,
    refusal: str | None = None,
    attrs: Mapping[str, str] | None = None,
    *,
    tenant: str,
    queue: EventQueue | None = None,
) -> bool:
    """Offer one event; True when queued. Never blocks, never raises."""
    try:
        event = ObserverEvent(
            tenant=tenant,
            kind=kind,
            subject=subject,
            state=state,
            refusal=refusal,
            attrs=dict(attrs or {}),
        )
        validate(event)
        return (queue or QUEUE).offer(event)
    except Exception:  # the producer's work never fails on observation
        logger.warning("observer: event %r was not queued", kind, exc_info=True)
        dropped(str(kind))
        return False


__all__ = [
    "ARBORA_KINDS",
    "MAX_ATTRS",
    "QUEUE",
    "QUEUE_SIZE",
    "dropped",
    "set_drop_hook",
    "EventQueue",
    "ObserverEvent",
    "ObserverEventInvalid",
    "emit",
    "validate",
]
