"""The reads of the engine catalog beside a pass, until it holds every connector."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Collection, Mapping
from typing import Any

from arbora.api.domain.fleet.catalog_reader import forget_snapshots
from arbora.fleet.catalog_refresh import refresh_serving_catalog
from arbora.fleet.onboarding_pass import OnboardingReport
from arbora.fleet.pack_showing import PackShowing, ShowState
from arbora.fleet.settled_effects import note_shown
from arbora.observability.boot_phases import boot_mark

__all__ = ["ServingCatalog"]

logger = logging.getLogger(__name__)

#: The pauses of the pass while the catalog can not be read yet, and after a refusal.
CATALOG_PAUSE_S = 0.1
CATALOG_RETRY_S = 1.0
CATALOG_TRIES = 5
#: The pause between two questions how far the packs are: a share of the time that it has
#: taken, within these bounds. A start is not over in the first minute, so nobody waits
#: longer than ``LOOK_SOON_S`` for the next question then.
LOOK_LEAST_S, LOOK_SOON_S, LOOK_MOST_S, LOOK_SHARE = 0.5, 1.0, 5.0, 20
START_S = 60.0


async def _nothing_known() -> Mapping[str, Any]:
    raise LookupError("nobody can say how far the packs are")


class ServingCatalog:
    """Reads the catalog again while a pass goes on (ARBORA-FLEET-R041.17.6).

    A connector is found and usable as soon as its own part is through. The reads run
    beside the imports, one at a time, and one read covers every group that is through.
    Only what a read held is through: the engine shows a pack some time after its import,
    so it is asked until it shows the others (ARBORA-FLEET-R041.17.11).
    """

    def __init__(
        self,
        multiplexer: Any,
        fleet: Collection[str],
        ready: Callable[[], bool],
        *,
        held: Callable[[], Awaitable[Mapping[str, Any]]] = _nothing_known,
        missing: Callable[[str, ShowState, Any], None] = lambda *_: None,
        shows: PackShowing | None = None,
    ) -> None:
        self._multiplexer = multiplexer
        self._fleet = fleet
        self._ready = ready
        self._held = held
        self._missing = missing
        self.shows = shows or PackShowing()
        self._report = OnboardingReport()
        self._replaced: set[str] = set()
        self._changed = asyncio.Event()
        self._over = False
        self._reads: asyncio.Task[None] | None = None
        #: No read begins before; a read may take half of the time at most.
        self._not_before = 0.0

    def follow(self, report: OnboardingReport) -> None:
        """Another group is through."""
        self._report = report
        replaced = report.changed - self._replaced
        self._replaced |= replaced
        if replaced.intersection(self._multiplexer.admitted_connectors()):
            # Nobody is served the pack before this one any longer.
            forget_snapshots(self._multiplexer._fleet_catalog_reader)
        self.shows.imported(report.recorded, ())
        self.shows.replaced(replaced)
        self.shows.imported(report.imported, report.changed)
        self._changed.set()

    async def __aenter__(self) -> ServingCatalog:
        self._reads = asyncio.create_task(self._read())
        return self

    async def __aexit__(self, failed: Any, *_rest: Any) -> None:
        assert self._reads is not None  # nosec B101 - entered before
        self._over = True
        self._changed.set()
        if failed is not None:
            self._reads.cancel()
        await asyncio.gather(self._reads, return_exceptions=True)

    async def _read(self) -> None:
        while await self._something_open():
            while not self._ready():
                await asyncio.sleep(CATALOG_PAUSE_S)
            await self._look()
            if self._read_is_due():
                await self._read_catalog()
            else:
                await asyncio.sleep(self._pause())

    async def _something_open(self) -> bool:
        while not (open_ := self._open()) and not self._over:
            await self._changed.wait()
            self._changed.clear()
        return bool(open_)

    def _open(self) -> set[str]:
        return self.shows.among(ShowState.PROJECTING, ShowState.READABLE)

    def _pause(self) -> float:
        """The longer the engine takes, the rarer it is asked."""
        waited = self.shows.waited_s()
        most = LOOK_SOON_S if waited < START_S else LOOK_MOST_S
        return min(most, max(LOOK_LEAST_S, waited / LOOK_SHARE))

    async def _look(self) -> None:
        """Ask the engine how far the packs are that no read can hold yet."""
        if not self.shows.among(ShowState.PROJECTING):
            return
        try:
            rows = await self._held()
        except Exception:  # then a read of the catalog has to tell
            logger.warning("the state of the packs is not readable", exc_info=True)
            rows = None
        for name in sorted(self.shows.look(rows)):
            self._missing(name, self.shows.state(name), (rows or {}).get(name))

    def _read_is_due(self) -> bool:
        """The last ones are read at once, others when the read before is paid for."""
        if not self.shows.among(ShowState.READABLE):
            return False
        last = not self.shows.among(ShowState.PROJECTING)
        return last or time.monotonic() >= self._not_before

    async def _read_catalog(self) -> None:
        """Read once for everything that can be read, and note what the read held."""
        covered = self.shows.among(ShowState.READABLE)
        began = time.monotonic()
        replaced = covered & self._report.changed
        current = await self._read_until_current(covered, replaced)
        ended = time.monotonic()
        self._not_before = ended + (ended - began)
        # A read that failed leaves the pack before this one in the catalog.
        old = set() if current else replaced
        held = covered & self._multiplexer.admitted_connectors() - old
        if self._over and not current:
            self._give_up(covered - held)
            covered = held
        self.shows.read(covered, held)
        note_shown(held)
        boot_mark("connectors_served")

    def _give_up(self, names: set[str]) -> None:
        self.shows.give_up(names)
        for name in sorted(names):
            self._missing(name, self.shows.state(name), None)

    async def _read_until_current(self, covered: set[str], replaced: set[str]) -> bool:
        """A read is refused when the catalog moves under it; then it is tried again."""
        seen = (self._multiplexer, self._report, self._fleet)
        for _ in range(CATALOG_TRIES):
            known = not replaced and covered <= self._multiplexer.admitted_connectors()
            if known or await refresh_serving_catalog(*seen, replaced):
                return True
            await asyncio.sleep(CATALOG_RETRY_S)
        return False
