"""Blocking writes in their order, without holding up the event loop (ARBORA-A2A-R001.10).

One loop serves every run and every person. A write that waits for the engine on that loop
stops all of them, so it waits on a thread. Each key has a line of its own: a slow write
delays only what comes after it for the same key.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

__all__ = ["InOrder"]


class InOrder:
    """The writes under way, one line for each key."""

    def __init__(self) -> None:
        self._last: dict[str, asyncio.Task[None]] = {}

    def put(self, key: str, write: Callable[[], None]) -> None:
        """Do ``write`` after those of ``key`` before it; at once where no loop runs.

        It runs in the context of this call, so it has the session of its caller.
        ``write`` handles its own failure.
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            write()
            return
        task = loop.create_task(self._after(self._last.get(key), write))
        self._last[key] = task
        task.add_done_callback(lambda done: self._forget(key, done))

    async def _after(
        self, before: asyncio.Task[None] | None, write: Callable[[], None]
    ) -> None:
        if before is not None:
            await asyncio.wait({before})
        await asyncio.to_thread(write)

    def _forget(self, key: str, done: asyncio.Task[None]) -> None:
        if self._last.get(key) is done:
            del self._last[key]

    async def done(self, key: str) -> None:
        """Return when everything that was put for ``key`` until now is written."""
        last = self._last.get(key)
        if last is not None:
            await asyncio.wait({last})
