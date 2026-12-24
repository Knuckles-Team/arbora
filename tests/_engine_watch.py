"""Watch the engine of a booted stack from outside: answer times and peak memory."""

from __future__ import annotations

import asyncio
import re
import threading
import time
from pathlib import Path
from typing import Any

#: The pause between two probe reads.
PAUSE_S = 0.25


def peak_memory_gb(socket_path: str) -> float:
    """The highest resident size so far of the engine that owns this socket."""
    for entry in Path("/proc").glob("[0-9]*"):
        try:
            command = (entry / "cmdline").read_bytes().split(b"\0")
            status = (entry / "status").read_text()
        except OSError:  # ended meanwhile
            continue
        if b"medulla-server" in command[0] and socket_path.encode() in command:
            found = re.search(r"VmHWM:\s+(\d+) kB", status)
            return int(found.group(1)) / 1024**2 if found else 0.0
    return 0.0


class EngineWatch:
    """One small graph read after the other on a connection of its own, timed."""

    def __init__(self, context: dict[str, Any]) -> None:
        self._context = context
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=lambda: asyncio.run(self._run()), daemon=True
        )
        self.took_s: list[float] = []
        self.refused = 0

    async def _run(self) -> None:
        from medulla import EngineResponseError, MedullaClient

        client = await MedullaClient.connect(**self._context)
        try:
            while not self._stop.is_set():
                began = time.monotonic()
                try:
                    await client.nodes.list_by_label("ConnectorPack", limit=1)
                except EngineResponseError:  # an answer all the same; counted apart
                    self.refused += 1
                self.took_s.append(time.monotonic() - began)
                await asyncio.sleep(PAUSE_S)
        finally:
            await client.close()

    def start(self) -> None:
        self._thread.start()

    def finish(self) -> list[float]:
        """Stop the reads and return every answer time, the shortest first."""
        self._stop.set()
        self._thread.join(timeout=60)
        return sorted(self.took_s)
