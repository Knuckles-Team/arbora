"""The order the serving process starts its own work in (ARBORA-HOST-R042).

The engine client is bound to the event loop that connected it. The process
start-up runs on one loop and ends; only then do the background services start
on their own thread and loop. Two live loops therefore never hold the client at
once, and the pool needs no per-loop copy.
"""

from __future__ import annotations

import asyncio
from typing import Any

from arbora.observability.state import Errors

__all__ = ["start_host_processes"]


def start_host_processes(invocation: Any, errors: Errors) -> Any:
    """Run the process start-up to its end, then start the background services.

    Returns the started :class:`~arbora.mcp_server.background.BackgroundHost`, or
    ``None`` when the host has no background service.
    """
    if invocation is None:
        return None
    if invocation.process_startup is not None:
        asyncio.run(invocation.process_startup())
    if not invocation.background_services:
        return None
    from arbora.mcp_server.background import BackgroundHost

    host = BackgroundHost(invocation.background_services, errors)
    host.start()
    return host
