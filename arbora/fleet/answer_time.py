"""Give a server a limit that counts its own time, not the time arbora is busy.

At a start one event loop talks to the whole fleet. While it is busy with other work, an
answer that has long arrived lies unread. A plain timeout then calls a healthy server
silent. Here only the time in which the loop was free to look counts against the server
(ARBORA-FLEET-R101.30).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Coroutine
from typing import Any

__all__ = ["within_own_time"]

#: How often the loop looks. A look that comes late counts as one step, however late.
STEP_S = 0.05


async def within_own_time[T](work: Coroutine[Any, Any, T], limit_s: float) -> T:
    """The result of ``work``; ``TimeoutError`` when the other side used up its limit."""
    task, left = asyncio.create_task(work), limit_s
    try:
        while left > 0:
            step = min(STEP_S, left)
            done, _ = await asyncio.wait({task}, timeout=step)
            if done:
                return task.result()
            left -= step
        raise TimeoutError
    finally:
        if not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
