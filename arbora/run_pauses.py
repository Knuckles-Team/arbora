"""A person's pause of a run and of everything below it (ARBORA-CAPACITY-R756, R756.1).

The pauses of a tree are one metadata key on the WorkItem of its first run, written with
the engine's compare-and-set (``arbora.work_items.write_pause``). The record is the truth:
every replica reads it, and a restart finds it. A run is held while it or a run above it
is paused, and one read of the first run says so at any depth. A pause of a child holds
its branch only, and it stays when the tree goes on.

A run asks before a step of its graph, before a model request and before a tool call. It
asks *before* it takes a place at the model, so a held run keeps no place from others.
What is under way ends and is recorded. While held, the run renews its own WorkItem lease
every poll, so the claim is not lost silently: when the renewal is refused the run stops
with an error. The time limit of the run stands still while it is held; that of a run
above it stands still anyway while its steps work. A pause has no end of its own, unless the
operator sets ``ARBORA_RUN_PAUSE_MAX_S``: then each held run ends after it with the reason
``PAUSED_TOO_LONG``. After ``ARBORA_RUN_PAUSE_NOTICE_S`` the person is reminded once. After
the pause the caller checks the right and the delegation of the run and of every run above
it, so what ended meanwhile refuses to go on. A stop cancels the work of the run, and so
it ends a pause at once. The same read shows a stop that was asked for in another process
(ARBORA-CAPACITY-R756.5), and the stop of all agents (``arbora.agent_stop``) is asked here
too: a run that was stopped begins nothing.

A read that fails is retried ``READ_ATTEMPTS`` times; a run nobody paused then goes on to
that check, but a run last read as paused keeps holding while the read fails, never
continuing on a pause it knows. Arbora has no shared engine-read retry rule, so this bound
is the one named here.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import Callable, Mapping, Sequence
from typing import Any, NoReturn

from medulla.client import EngineResponseError

from arbora import work_items
from arbora.agent_stop import AgentStops
from arbora.core.run_end import CANCELLED, RunEnd, RunEnded
from arbora.core.settings import RuntimeConfig
from arbora.core.tool_work import only_waits
from arbora.core.work_item_errors import WorkItemBackendUnavailable

__all__ = [
    "PAUSE_POLL_SECONDS",
    "READ_ATTEMPTS",
    "PausedRunEnded",
    "PausedTooLong",
    "RunPauses",
    "RunStopped",
]

#: How often a held run re-reads its pause record and renews its lease.
PAUSE_POLL_SECONDS = 5.0
#: How many times one failed read of the pause record is tried before it is given up.
READ_ATTEMPTS = 3
_READ_ERRORS = (OSError, EngineResponseError, WorkItemBackendUnavailable)
logger = logging.getLogger(__name__)


#: The answer of a read that failed on every attempt (not a WorkItem, not absent).
_UNREADABLE: Any = object()


def _told_nobody(_event: dict[str, Any]) -> None:
    """No host records the events of this holder."""


def _reaches_nobody(_person: str, _text: str) -> None:
    """No host brings a reminder to the person."""


class PausedRunEnded(RuntimeError):
    """The run ended, or lost its claim, while it was paused."""


class RunStopped(RunEnded):
    """A run without a worker of its own was stopped."""

    @classmethod
    def of(cls, run_id: str) -> RunStopped:
        return cls(RunEnd.RUN_CANCELLED, detail=f"run {run_id} was stopped")


class PausedTooLong(RunEnded):
    """Nobody resumed the run within the time that the operator allows."""

    @classmethod
    def after(cls, run_id: str, seconds: float) -> PausedTooLong:
        detail = f"run {run_id} was paused for {seconds:g} s"
        return cls(RunEnd.PAUSED_TOO_LONG, detail=detail)


def _stop(run: Any) -> NoReturn:
    """End ``run`` as stopped; its worker keeps the reason for every later effect."""
    worker = getattr(run, "worker", None)
    if worker is not None:
        worker.refuse(CANCELLED)
    raise RunStopped.of(run.run_id)


def _require_not_stopped(run: Any, record: Mapping[str, Any], line: list[str]) -> None:
    """End ``run`` when it, or a run above it, was asked to stop on the ``record``."""
    if not work_items.stops_of(record).keys().isdisjoint(line):
        _stop(run)


def _lease_engine(run: Any, engine: Any) -> Any:
    """The worker that holds the run's lease, else ``engine``."""
    return getattr(run, "worker", None) or engine


class RunPauses:
    """Holds a run while it or a run above it is paused."""

    def __init__(
        self,
        engine_of: Callable[[], Any],
        *,
        poll_s: float = PAUSE_POLL_SECONDS,
        max_s: float | None = None,
        notice_s: float = math.inf,
        emit: Callable[[dict[str, Any]], None] = _told_nobody,
        tell: Callable[[str, str], None] = _reaches_nobody,
        stops: AgentStops | None = None,
        hold_s: float = work_items.RUN_HOLD_SECONDS,
    ) -> None:
        #: How long a worker holds a run without a word; the operator sets it.
        self.hold_s = hold_s
        #: The stop of all agents; the host always has one.
        self.stops = stops
        self._engine_of, self._poll_s, self._max_s = engine_of, poll_s, max_s
        self._notice_s, self._emit, self._tell = notice_s, emit, tell
        #: The pauses whose person was reminded, by the paused run and its beginning.
        self._reminded: set[tuple[str, int]] = set()
        #: Runs last read as paused. It is used when a read fails, and to tell a change once.
        self._known: set[str] = set()

    @classmethod
    def of(
        cls, engine_of: Callable[[], Any], config: RuntimeConfig, host: Any = None
    ) -> RunPauses:
        """The holder with the operator's limits; ``host`` records and brings its words."""
        return cls(
            engine_of,
            max_s=config.run_pause_max_s,
            notice_s=config.run_pause_notice_s,
            emit=getattr(host, "emit", _told_nobody),
            tell=getattr(host, "tell", _reaches_nobody),
            stops=AgentStops(engine_of),
            hold_s=config.agent_dispatch_claim_ttl_s,
        )

    async def hold(self, run: Any, above: Sequence[Any] = ()) -> None:
        """Return when ``run`` is not paused, for itself or by a run ``above`` it.

        ``run`` is the native run context or ``None``; ``above`` begins with the run that
        started it and ends with the first run of the tree.
        """
        engine = self._engine_of()
        if run is None or engine is None:
            return
        if not await self._paused(engine, run, above):
            return
        async with only_waits(for_a_person=True):
            while await self._paused(engine, run, above):
                await asyncio.sleep(self._poll_s)

    async def _paused(self, engine: Any, run: Any, above: Sequence[Any]) -> bool:
        """Whether ``run`` is held now, renewing its lease when it is.

        Raises ``PausedRunEnded`` when the run is no longer held or the renewal is refused.
        """
        await self._require_allowed(run)
        first = above[-1] if above else run
        item = await self._read(engine, first)
        if item is _UNREADABLE:
            return run.run_id in self._known
        since = self._held_since(run, first, item, above)
        if since is None:
            return False
        self._require_time(run, since)
        await self._remind(run, first, since)
        return await self._renewed(engine, run)

    async def stopped_for(self, tenant: str, person: str) -> bool:
        """Whether the agents of ``person`` are stopped, for a run that nobody holds."""
        return self.stops is not None and await self.stops.stopped_for(tenant, person)

    async def _require_allowed(self, run: Any) -> None:
        """End a run whose person, or an administrator, stopped all agents."""
        if self.stops is not None and await self.stops.stopped(run.session):
            _stop(run)

    def _held_since(
        self,
        run: Any,
        first: Any,
        item: Mapping[str, Any] | None,
        above: Sequence[Any],
    ) -> int | None:
        """Since when the read ``item`` holds ``run``; ``PausedRunEnded`` when it ended."""
        record = item or {}
        if record.get("status") not in ("leased", "running"):
            self._known.discard(run.run_id)
            raise PausedRunEnded(f"run {first.run_id} ended while paused")
        pauses = work_items.pauses_of(record)
        line = [str(one.work_item_id) for one in (run, *above)]
        _require_not_stopped(run, record, line)
        since = min((pauses[one] for one in line if one in pauses), default=None)
        self._note(run, [one for one in line if one in pauses])
        return since

    def _note(self, run: Any, paused_by: list[str]) -> None:
        """Keep whether ``run`` is held, and tell a change once on its record."""
        if bool(paused_by) == (run.run_id in self._known):
            return
        if paused_by:
            self._known.add(run.run_id)
            told = {"type": "run_paused", "paused_by": paused_by}
        else:
            self._known.discard(run.run_id)
            told = {"type": "run_resumed"}
        self._emit({**told, "run_id": run.run_id, "at_ms": int(time.time() * 1000)})

    async def _remind(self, run: Any, first: Any, since_ms: int) -> None:
        """Tell the person once that their pause still holds; a failure changes nothing."""
        person = str(run.session.actor.actor_id)
        await self.remind(person, first.run_id, str(first.work_item_id), since_ms)

    async def remind(
        self, person: str, run_id: str, item_id: str, since_ms: int
    ) -> None:
        """The same for a paused run that no process holds after a restart."""
        pause = (item_id, since_ms)
        waited_s = time.time() - since_ms / 1000
        if waited_s < self._notice_s or pause in self._reminded:
            return
        self._reminded.add(pause)
        text = (
            f"Your run {run_id} is paused since {waited_s / 3600:.0f} hours. "
            "It goes on when you resume it, and you can also stop it."
        )
        try:
            await asyncio.to_thread(self._tell, person, text)
        except Exception:  # a reminder never changes the run
            logger.warning("the reminder of a pause was not sent", exc_info=True)

    def _require_time(self, run: Any, since_ms: int) -> None:
        """End a run whose pause lasts longer than allowed."""
        if self.too_long(since_ms):
            self._known.discard(run.run_id)
            raise PausedTooLong.after(run.run_id, self._max_s or 0)

    def too_long(self, since_ms: int) -> bool:
        """Whether a pause, by its own record, lasts longer than the operator allows."""
        waited_ms = time.time() * 1000 - since_ms
        return self._max_s is not None and waited_ms > self._max_s * 1000

    async def _read(self, engine: Any, run: Any) -> Mapping[str, Any] | None:
        """The WorkItem of ``run``, retried on a read error, or ``_UNREADABLE``."""
        for attempt in range(READ_ATTEMPTS):
            try:
                return await asyncio.to_thread(
                    work_items.get_work_item, engine, run.work_item_id
                )
            except _READ_ERRORS:
                logger.warning(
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
            lease_ttl_s=self.hold_s,
        )
        if not kept:
            self._known.discard(run.run_id)
            raise PausedRunEnded(f"run {run.run_id} lost its claim while paused")
        return True
