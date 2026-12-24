"""Take a thread lock from a coroutine without blocking its event loop."""

from __future__ import annotations

import asyncio
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

__all__ = ["WriterTurns", "in_turn", "turns_of"]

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


@dataclass(frozen=True, slots=True)
class WriterTurns:
    """The writes that go to one engine one after the other; its client pool holds them."""

    #: Two writers of the fleet's catalog would give their receipts the same numbers.
    catalog: threading.Lock = field(default_factory=threading.Lock)
    #: The engine numbers all blob writes of a tenant in one row, so two at the same
    #: time refuse each other whatever they hold.
    blobs: threading.Lock = field(default_factory=threading.Lock)


def turns_of(client: Any) -> WriterTurns:
    """The turns of the engine behind ``client``; a client of its own has its own."""
    turns = getattr(client, "writer_turns", None)
    return turns if isinstance(turns, WriterTurns) else WriterTurns()
