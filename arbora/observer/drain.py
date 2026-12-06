"""The one drain task of the observer queue (ARBORA-OPS-R960.2).

``drain`` takes events from the bounded queue in order and sends each as an engine
``ObserverAppend`` under the arbora service principal and the event's tenant. A failed
append is counted in ``arbora_observer_append_failed_total{kind}`` and the event is dropped:
the drain never raises and never stops while the process runs.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from arbora.observer import emit as observer

__all__ = [
    "APPEND_METHOD",
    "append_failed_total",
    "append_params",
    "drain",
    "drain_once",
]

logger = logging.getLogger(__name__)

APPEND_METHOD = "ObserverAppend"
#: ``(method, params, tenant)``: one engine send under the service principal.
Send = Callable[[str, dict[str, Any], str], Awaitable[Any]]


def append_failed_total(kind: str) -> int:
    """``arbora_observer_append_failed_total`` for one kind."""
    return observer.STATE.failed_total(kind)


def append_params(event: observer.ObserverEvent) -> dict[str, Any]:
    """The ``ObserverAppend`` request for one event."""
    return {
        "kind": event.kind.value,
        "subject": event.subject,
        "state": event.state,
        "refusal": event.refusal,
        "attrs": dict(event.attrs),
    }


async def drain_once(send: Send, event: observer.ObserverEvent) -> bool:
    """Append one event; ``False`` when the engine refused or failed it."""
    try:
        from medulla.generated import METHOD_IDS

        if APPEND_METHOD not in METHOD_IDS:
            observer.STATE.record_failure(event.kind.value)
            logger.debug("the pinned engine does not serve %s", APPEND_METHOD)
            return False
        await send(APPEND_METHOD, append_params(event), event.tenant)
    except Exception:
        observer.STATE.record_failure(event.kind.value)
        logger.warning("observer event not appended", exc_info=True)
        return False
    return True


async def drain(send: Send) -> None:
    """Append queued events in order until cancelled."""
    observer.STATE.bind_loop(asyncio.get_running_loop())
    queue = observer.STATE.events()
    try:
        while True:
            await drain_once(send, await queue.get())
    finally:
        observer.STATE.bind_loop(None)
