"""The one drain task of the observer queue (ARBORA-OPS-R960.2).

``drain`` takes each queued event in order and appends it to the engine under
the arbora service principal and the event's tenant. A failed append is logged
and counted as dropped; the next event still goes.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from arbora.observability.gateway_metrics import OBSERVER_DROPPED
from arbora.observer.emit import QUEUE, EventQueue, ObserverEvent

logger = logging.getLogger(__name__)

#: The engine method of the observer log append (MEDULLA-IDENTITY-R023.16).
APPEND_METHOD = "ObserverAppend"

Sender = Callable[[ObserverEvent], Awaitable[Any]]


def append_request(event: ObserverEvent) -> dict[str, Any]:
    """The ``ObserverAppend`` request of one event; absent fields are omitted."""
    request: dict[str, Any] = {"kind": event.kind, "attrs": dict(event.attrs)}
    for name in ("subject", "state", "refusal"):
        value = getattr(event, name)
        if value is not None:
            request[name] = value
    return request


async def drain(send: Sender, queue: EventQueue | None = None) -> None:
    """Send queued events one at a time, forever; cancel the task to stop."""
    source = queue or QUEUE
    source.bind(asyncio.get_running_loop())
    while True:
        event = await source.get()
        try:
            await send(event)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning("observer: append of %r failed", event.kind, exc_info=True)
            OBSERVER_DROPPED.labels(kind=event.kind).inc()


def engine_sender(
    pool: Any, graph: str, connect_context: Callable[[str], Any]
) -> Sender:
    """Append through the engine as the service principal of the event's tenant."""

    async def send(event: ObserverEvent) -> Any:
        from medulla.generated import METHOD_IDS, send_by_id

        if APPEND_METHOD not in METHOD_IDS:
            raise RuntimeError(f"the installed engine does not serve {APPEND_METHOD}")
        client = await pool.connected_client(connect_context(event.tenant), graph)
        return await send_by_id(
            client, APPEND_METHOD, {"request": append_request(event)}, graph
        )

    return send


__all__ = ["APPEND_METHOD", "Sender", "append_request", "drain", "engine_sender"]
