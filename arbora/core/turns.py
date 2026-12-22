"""Take a thread lock from a coroutine without blocking its event loop."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

__all__ = ["in_turn"]

_PAUSE_S = 0.005


@asynccontextmanager
async def in_turn(lock: threading.Lock) -> AsyncIterator[None]:
    """Hold ``lock``: the boot, a pass and a reconnect run on loops of their own."""
    while not lock.acquire(blocking=False):
        await asyncio.sleep(_PAUSE_S)
    try:
        yield
    finally:
        lock.release()
