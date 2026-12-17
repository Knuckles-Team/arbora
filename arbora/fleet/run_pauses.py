"""A person's pause of a running agent, held in the run's durable record (ARBORA-CAPACITY-R756).

The pause is one metadata key of the run's WorkItem, written with the engine's
compare-and-set (``arbora.work_items.write_pause``). Nothing is kept in the process: every
replica reads the same record, a restart finds it, and a run reclaimed after its lease
expired stays paused because it reads the record before its next model request.

A paused run holds *before* it asks for a model slot, so it never keeps a slot from
other runs; the request already in flight finishes and releases its slot first. While
held, the run renews its WorkItem lease every poll, so the claim is not lost silently:
when the renewal is refused (the lease was lost) the run stops with an error. A run has
no wall-clock deadline of its own beyond the lease; its delegation is checked when a
reclaimed run resumes, so a delegation that expired while paused refuses the resume.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from arbora import work_items

__all__ = ["PAUSE_POLL_SECONDS", "PausedRunEnded", "RunPauses"]

#: How often a held run re-reads its pause record and renews its lease.
PAUSE_POLL_SECONDS = 5.0


class PausedRunEnded(RuntimeError):
    """The run ended, or lost its claim, while it was paused."""


class RunPauses:
    """Holds a run's model requests while its WorkItem carries the pause record."""

    def __init__(
        self,
        engine_of: Callable[[], Any],
        *,
        poll_s: float = PAUSE_POLL_SECONDS,
    ) -> None:
        self._engine_of, self._poll_s = engine_of, poll_s

    async def hold(self, run: Any) -> None:
        """Return when ``run`` is not paused; ``run`` is the native run context or ``None``."""
        engine = self._engine_of()
        while await self._paused(engine, run):
            await asyncio.sleep(self._poll_s)

    @staticmethod
    async def _paused(engine: Any, run: Any) -> bool:
        """Whether ``run`` is paused now, renewing its lease when it is.

        Raises ``PausedRunEnded`` when the run is no longer held or the renewal is refused.
        """
        item = await asyncio.to_thread(
            work_items.get_work_item, engine, run.work_item_id
        )
        if item is None or item.get("status") not in ("leased", "running"):
            raise PausedRunEnded(f"run {run.run_id} ended while paused")
        if work_items.paused_at(item) is None:
            return False
        kept = await asyncio.to_thread(
            work_items.heartbeat,
            engine,
            run.work_item_id,
            run.claim,
            lease_ttl_s=work_items.RUN_LEASE_SECONDS,
        )
        if not kept:
            raise PausedRunEnded(f"run {run.run_id} lost its claim while paused")
        return True
