"""The order the serving process starts its own work in (ARBORA-HOST-R042).

The process start-up runs to its end first; it holds the checks that refuse a start. The
background services start once arbora serves, on their own thread and loop, so they take
nothing from the start that people wait for (ARBORA-HOST-R051.3).
"""

from __future__ import annotations

import asyncio
from typing import Any

from arbora.observability.state import Errors

__all__ = ["run_process_startup", "start_background_services"]


def run_process_startup(invocation: Any) -> None:
    """Run the process start-up to its end, on a loop of its own."""
    if invocation is not None and invocation.process_startup is not None:
        asyncio.run(invocation.process_startup())


def start_background_services(invocation: Any, errors: Errors) -> Any:
    """Start the background services of the host.

    Returns the started :class:`~arbora.mcp_server.background.BackgroundHost`, or
    ``None`` when the host has no background service.
    """
    if invocation is None or not invocation.background_services:
        return None
    from arbora.mcp_server.background import BackgroundHost

    host = BackgroundHost(invocation.background_services, errors)
    host.start()
    return host
