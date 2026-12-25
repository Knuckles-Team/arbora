"""A person's pause of a running agent, held in the run's durable record (ARBORA-CAPACITY-R756).

The pause is one metadata key of the run's WorkItem, written with the engine's
compare-and-set (``arbora.work_items.write_pause``). The record is the truth: every
replica reads it, a restart finds it, and a run reclaimed after its lease expired stays
paused because it reads the record before its next model request. A pause means
something only while the item is leased or running; every reader filters on that, and an
item that goes back to ``ready`` for a retry keeps the record, so it is paused again once
it is held.

A paused run holds *before* it asks for a model slot, so it never keeps a slot from
other runs; the request already in flight finishes and releases its slot first. While
held, the run renews its WorkItem lease every poll, so the claim is not lost silently:
when the renewal is refused (the lease was lost) the run stops with an error. The time
limit of the run stands still while it is held. A pause has a limit of its own: after
``ARBORA_RUN_PAUSE_MAX_S`` the run ends with the reason ``PAUSED_TOO_LONG``. The
delegation is checked when a reclaimed run resumes, so a delegation that expired while
paused refuses the resume.

Every model request reads the record once. A read that fails is retried
``READ_ATTEMPTS`` times; a run nobody paused then goes on (one transient engine error
does not kill it), but a run last read as paused keeps holding while the read fails,
never continuing on a pause it knows. Arbora has no shared engine-read retry rule, so
this bound is the one named here.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Mapping
from typing import Any

from medulla.client import EngineResponseError

from arbora import work_items
from arbora.core.run_end import RunEnd, RunEnded
from arbora.core.work_item_errors import WorkItemBackendUnavailable

__all__ = [
    "PAUSE_MAX_SECONDS",
    "PAUSE_POLL_SECONDS",
    "READ_ATTEMPTS",
    "PausedRunEnded",
    "PausedTooLong",
    "RunPauses",
]

#: How often a held run re-reads its pause record and renews its lease.
PAUSE_POLL_SECONDS = 5.0
#: How long a pause may last unless the operator sets ``ARBORA_RUN_PAUSE_MAX_S``.
PAUSE_MAX_SECONDS = 604_800.0
#: How many times one failed read of the pause record is tried before it is given up.
READ_ATTEMPTS = 3
_READ_ERRORS = (OSError, EngineResponseError, WorkItemBackendUnavailable)
_LOG = logging.getLogger(__name__)


#: The answer of a read that failed on every attempt (not a WorkItem, not absent).
_UNREADABLE: Any = object()


class PausedRunEnded(RuntimeError):
    """The run ended, or lost its claim, while it was paused."""


class PausedTooLong(RunEnded):
    """Nobody resumed the run within the time that the operator allows."""

    @classmethod
    def after(cls, run_id: str, seconds: float) -> PausedTooLong:
        detail = f"run {run_id} was paused for {seconds:g} s"
        return cls(RunEnd.PAUSED_TOO_LONG, detail=detail)


def _lease_engine(run: Any, engine: Any) -> Any:
    """The worker that holds the run's lease, else ``engine``."""
    return getattr(run, "worker", None) or engine


class RunPauses:
    """Holds a run's model requests while its WorkItem carries the pause record."""

    def __init__(
        self,
        engine_of: Callable[[], Any],
        *,
        poll_s: float = PAUSE_POLL_SECONDS,
        max_s: float = PAUSE_MAX_SECONDS,
    ) -> None:
        self._engine_of, self._poll_s, self._max_s = engine_of, poll_s, max_s
        #: Runs last read as paused: a cache of the record, used only when a read fails.
        self._known: set[str] = set()

    async def hold(self, run: Any) -> None:
        """Return when ``run`` is not paused; ``run`` is the native run context or ``None``."""
        engine = self._engine_of()
        while await self._paused(engine, run):
            await asyncio.sleep(self._poll_s)

    async def _paused(self, engine: Any, run: Any) -> bool:
        """Whether ``run`` is paused now, renewing its lease when it is.

        Raises ``PausedRunEnded`` when the run is no longer held or the renewal is refused.
        """
        if run is None or engine is None:
            return False
        item = await self._read(engine, run)
        if item is _UNREADABLE:
            return run.run_id in self._known
        if not self._is_paused(run, item):
            return False
        self._require_time(run, item)
        return await self._renewed(engine, run)

    def _is_paused(self, run: Any, item: Mapping[str, Any] | None) -> bool:
        """Whether the read ``item`` holds ``run`` paused; ``PausedRunEnded`` when it ended."""
        record = item or {}
        held = record.get("status") in ("leased", "running")
        if held and work_items.paused_at(record) is not None:
            self._known.add(run.run_id)
            return True
        self._known.discard(run.run_id)
        if not held:
            raise PausedRunEnded(f"run {run.run_id} ended while paused")
        return False

    def _require_time(self, run: Any, item: Mapping[str, Any] | None) -> None:
        """End a run whose pause, by its own record, lasts longer than allowed."""
        since_ms = work_items.paused_at(item or {}) or 0
        if time.time() * 1000 - since_ms <= self._max_s * 1000:
            return
        self._known.discard(run.run_id)
        raise PausedTooLong.after(run.run_id, self._max_s)

    async def _read(self, engine: Any, run: Any) -> Mapping[str, Any] | None:
        """The run's WorkItem, retried on a read error, or ``_UNREADABLE`` when it stays so."""
        for attempt in range(READ_ATTEMPTS):
            try:
                return await asyncio.to_thread(
                    work_items.get_work_item, engine, run.work_item_id
                )
            except _READ_ERRORS:
                _LOG.warning(
                    "pause record of run %s unreadable (attempt %d)",
                    run.run_id,
                    attempt + 1,
                    exc_info=True,
                )
                await asyncio.sleep(self._poll_s / READ_ATTEMPTS)
        return _UNREADABLE

    async def _renewed(self, engine: Any, run: Any) -> bool:
        """Renew the held lease; ``True`` (still paused) or ``PausedRunEnded`` when refused."""
        kept = await asyncio.to_thread(
            work_items.heartbeat,
            _lease_engine(run, engine),
            run.work_item_id,
            run.claim,
            lease_ttl_s=work_items.RUN_HOLD_SECONDS,
        )
        if not kept:
            self._known.discard(run.run_id)
            raise PausedRunEnded(f"run {run.run_id} lost its claim while paused")
        return True
