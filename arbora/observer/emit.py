"""One emit path with a bounded queue (ARBORA-OPS-R960.2).

Every producer calls :func:`emit` and nothing else. ``emit`` validates the event against
the append limits, puts it on a bounded queue of :data:`QUEUE_SIZE` and returns. It never
blocks and never raises into its caller. A full queue drops the new event and counts it in
``arbora_observer_dropped_total{kind}``. The drain task of ``ARBORA-OPS-R960.2`` takes
events from :data:`STATE` in order and appends each to the engine observer log.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from types import MappingProxyType

QUEUE_SIZE = 4096
#: The append limits an event must meet before it is queued (``MEDULLA-IDENTITY-R023.16``).
MAX_SUBJECT = 256
MAX_STATE = 64
MAX_REFUSAL = 64
MAX_ATTRS = 16
MAX_ATTR_KEY = 64
MAX_ATTR_VALUE = 256

logger = logging.getLogger(__name__)


class ObserverKind(StrEnum):
    """The eleven kinds of observer event."""

    ADMISSION = "admission"
    RELEASE_GATE = "release_gate"
    CI_GATE = "ci_gate"
    ALERT = "alert"
    SECURITY_AUDIT = "security_audit"
    REMEDIATION = "remediation"
    EVOLUTION_PROPOSAL = "evolution_proposal"
    A2A_HANDOFF = "a2a_handoff"
    SANDBOX = "sandbox"
    QUERY = "query"
    DECISION = "decision"


@dataclass(frozen=True, slots=True)
class ObserverEvent:
    """One event as queued: the tenant is the verified tenant of the emitting context."""

    kind: ObserverKind
    subject: str
    state: str
    refusal: str
    attrs: Mapping[str, str] = field(default_factory=dict)
    tenant: str = ""


class EventRefused(ValueError):
    """The event does not meet the append limits; it is never queued."""


class ObserverState:
    """The bounded queue, its drop and append-failure counts and the drain loop.

    The object owns its state and changes it only through its own methods
    (ARBORA-OPS-R960.2).
    """

    def __init__(self) -> None:
        self._queue: asyncio.Queue[ObserverEvent] | None = None
        self._dropped: Counter[str] = Counter()
        self._failed: Counter[str] = Counter()
        #: The loop the drain task runs on; an event emitted from another
        #: thread crosses to it.
        self._drain_loop: asyncio.AbstractEventLoop | None = None

    def bind_loop(self, loop: asyncio.AbstractEventLoop | None) -> None:
        """Name the loop the drain task runs on, or ``None`` when it stops."""
        self._drain_loop = loop

    def events(self) -> asyncio.Queue[ObserverEvent]:
        """The one bounded queue the drain task reads."""
        if self._queue is None:
            self._queue = asyncio.Queue(maxsize=QUEUE_SIZE)
        return self._queue

    def dropped_total(self, kind: str) -> int:
        """``arbora_observer_dropped_total`` for one kind."""
        return self._dropped[kind]

    def failed_total(self, kind: str) -> int:
        """``arbora_observer_append_failed_total`` for one kind."""
        return self._failed[kind]

    def record_failure(self, kind: str) -> None:
        """Count one append the engine refused or failed."""
        self._failed[kind] += 1

    def enqueue(self, event: ObserverEvent) -> bool:
        """Queue one validated event; an event from another thread crosses to the drain loop."""
        loop = self._drain_loop
        if loop is not None and not _on_loop(loop):
            loop.call_soon_threadsafe(self.put, event)
            return True
        return self.put(event)

    def put(self, event: ObserverEvent) -> bool:
        """Queue an event; a full queue drops it and counts it."""
        try:
            self.events().put_nowait(event)
        except asyncio.QueueFull:
            self._dropped[event.kind.value] += 1
            return False
        return True

    def clear(self) -> None:
        """A fresh queue, zero counts and no bound drain loop."""
        self._queue = None
        self._dropped.clear()
        self._failed.clear()
        self._drain_loop = None


#: The process-wide state every producer emits to and the one drain task reads.
STATE = ObserverState()


def _text(name: str, value: str, limit: int, *, required: bool) -> str:
    if not isinstance(value, str) or (required and not value):
        raise EventRefused(f"{name} must be a non-empty string")
    if len(value.encode()) > limit or any(ord(c) < 32 for c in value):
        raise EventRefused(f"{name} exceeds its limit or holds a control character")
    return value


def validate(
    kind: str,
    subject: str,
    state: str,
    refusal: str,
    attrs: Mapping[str, str],
    tenant: str = "",
) -> ObserverEvent:
    """The event, or :class:`EventRefused` naming the field that fails."""
    clean = {
        _text("attr key", k, MAX_ATTR_KEY, required=True): _text(
            "attr value", v, MAX_ATTR_VALUE, required=False
        )
        for k, v in attrs.items()
    }
    if len(clean) > MAX_ATTRS:
        raise EventRefused("attrs exceeds its limit")
    return ObserverEvent(
        ObserverKind(kind),
        _text("subject", subject, MAX_SUBJECT, required=True),
        _text("state", state, MAX_STATE, required=True),
        _text("refusal", refusal, MAX_REFUSAL, required=False),
        MappingProxyType(clean),
        tenant,
    )


def _verified_tenant() -> str:
    from arbora.security.session import current_session

    session = current_session()
    return str(session.tenant) if session is not None else ""


def _tenant_of(tenant: str | None) -> str:
    return _verified_tenant() if tenant is None else tenant


def emit(
    kind: ObserverKind | str,
    subject: str,
    state: str,
    refusal: str = "",
    attrs: Mapping[str, str] | None = None,
    *,
    tenant: str | None = None,
) -> bool:
    """Queue one event; ``True`` when queued. Never blocks and never raises.

    The event's tenant is the verified tenant of the emitting context unless the producer
    holds the verified caller already and passes its ``tenant``.
    """
    try:
        event = validate(
            str(kind), subject, state, refusal, attrs or {}, _tenant_of(tenant)
        )
        return STATE.enqueue(event)
    except Exception:
        logger.warning("observer event not queued", exc_info=True)
        return False


def _on_loop(loop: asyncio.AbstractEventLoop) -> bool:
    try:
        return asyncio.get_running_loop() is loop
    except RuntimeError:
        return False
