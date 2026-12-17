"""Which running agents a person has paused (ARBORA-CAPACITY-R756).

A paused run holds at its next model request: the request already in flight completes,
the next one waits here until the run is resumed. The engine and the harness have no
paused state of their own, so this is the host's own cooperative gate. It is held in the
process that runs the agent; a restart reclaims the run through its WorkItem lease and
the run starts unpaused. It names runs only: ownership is checked by the served
operation before it touches this registry.
"""

from __future__ import annotations

import asyncio

__all__ = ["RunPauses"]


class RunPauses:
    """The paused run ids and the event each paused run's next request waits on."""

    def __init__(self) -> None:
        self._resumed: dict[str, asyncio.Event] = {}

    def is_paused(self, run_id: str) -> bool:
        return run_id in self._resumed

    def pause(self, run_id: str) -> bool:
        """Pause ``run_id``; ``False`` when it is already paused."""
        if run_id in self._resumed:
            return False
        self._resumed[run_id] = asyncio.Event()
        return True

    def resume(self, run_id: str) -> bool:
        """Resume ``run_id``; ``False`` when it is not paused."""
        event = self._resumed.pop(run_id, None)
        if event is None:
            return False
        event.set()
        return True

    async def hold(self, run_id: str | None) -> None:
        """Wait while ``run_id`` is paused; a run that is not paused passes at once."""
        event = self._resumed.get(run_id) if run_id else None
        if event is not None:
            await event.wait()
