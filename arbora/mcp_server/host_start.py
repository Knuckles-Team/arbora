"""The order the serving process starts its own work in (ARBORA-HOST-R042).

The process start-up runs to its end first; it holds the checks that refuse a start. The
background services start once arbora serves, on their own thread and loop, so they take
nothing from the start that people wait for (ARBORA-HOST-R051.3).
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable, Sequence
from typing import Any

from arbora.observability.state import Errors

__all__ = ["beside_the_start", "run_process_startup", "start_background_services"]

logger = logging.getLogger(__name__)


def beside_the_start(load: Callable[[], None]) -> Callable[[], None]:
    """Run ``load`` beside the rest of the start; the answer waits until it is done.

    A failure is logged and ends no start: the first use meets it again and names it.
    """

    def loaded() -> None:
        try:
            load()
        except Exception:
            logger.warning("a library was not loaded at the start", exc_info=True)

    thread = threading.Thread(target=loaded, name="arbora-libraries", daemon=True)
    thread.start()
    return thread.join


def run_process_startup(invocation: Any) -> None:
    """Run the process start-up to its end, on a loop of its own."""
    if invocation is not None and invocation.process_startup is not None:
        asyncio.run(invocation.process_startup())


def start_background_services(
    invocation: Any, errors: Errors, more: Sequence[Any] = ()
) -> Any:
    """Start the background services of the host.

    Returns the started :class:`~arbora.mcp_server.background.BackgroundHost`, or
    ``None`` when the host has no background service.
    """
    if invocation is None:
        return None
    services = (*invocation.background_services, *more)
    if not services:
        return None
    from arbora.mcp_server.background import BackgroundHost

    host = BackgroundHost(services, errors)
    host.start()
    return host
