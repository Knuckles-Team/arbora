"""One emit path with a bounded queue (ARBORA-OPS-R960.2).

Every producer calls :func:`emit` and nothing else. ``emit`` validates the event against
the append limits, puts it on a bounded queue of :data:`QUEUE_SIZE` and returns. It never
blocks and never raises into its caller. A full queue drops the new event and counts it in
``arbora_observer_dropped_total{kind}``. The drain task of ``ARBORA-OPS-R960.2`` takes events
from :func:`events` in order and appends each to the engine observer log.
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


_queue: asyncio.Queue[ObserverEvent] | None = None
_dropped: Counter[str] | None = None
#: The loop the drain task runs on; an event emitted from another thread crosses to it.
_drain_loop: asyncio.AbstractEventLoop | None = None


def bind_loop(loop: asyncio.AbstractEventLoop | None) -> None:
    """Name the loop the drain task runs on, or ``None`` when it stops."""
    global _drain_loop
    _drain_loop = loop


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


def events() -> asyncio.Queue[ObserverEvent]:
    """The one bounded queue the drain task reads."""
    global _queue
    if _queue is None:
        _queue = asyncio.Queue(maxsize=QUEUE_SIZE)
    return _queue


def _drop_counter() -> Counter[str]:
    """The drop counter, created on first drop so import leaves no mutable state."""
    global _dropped
    if _dropped is None:
        _dropped = Counter()
    return _dropped


def dropped_total(kind: str) -> int:
    """``arbora_observer_dropped_total`` for one kind."""
    return 0 if _dropped is None else _dropped[kind]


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
        return _enqueue(event)
    except Exception:
        logger.warning("observer event not queued", exc_info=True)
        return False


def _enqueue(event: ObserverEvent) -> bool:
    loop = _drain_loop
    if loop is not None and not _on_loop(loop):
        loop.call_soon_threadsafe(_put, event)
        return True
    return _put(event)


def _on_loop(loop: asyncio.AbstractEventLoop) -> bool:
    try:
        return asyncio.get_running_loop() is loop
    except RuntimeError:
        return False


def _put(event: ObserverEvent) -> bool:
    """Queue an event; a full queue drops it and counts it."""
    try:
        events().put_nowait(event)
    except asyncio.QueueFull:
        _drop_counter()[event.kind.value] += 1
        return False
    return True
