"""Bring the packs of a whole fleet into the engine together (ARBORA-FLEET-R041.17.4).

Connectors are read and checked at the same time. Two steps follow. The first takes every
connector that is ready: it reads what they need, the policy judges all of their imports at
once, and the packs are imported a few at a time. While it works, the next group gathers in
front of it, so a slow connector delays nobody. The second takes every connector whose pack
is in: their catalogs and receipts share one write. That write holds the graph that an
import needs too, so it waits until no connector is left that could be imported now.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Sequence,
)
from dataclasses import dataclass, field
from typing import Any

from arbora.fleet.catalog_write import CatalogWrite

logger = logging.getLogger(__name__)

__all__ = ["GroupImport", "Prepared", "import_fleet"]

#: How many connectors are read at the same time.
READ_AT_ONCE = 32
#: How many packs are imported at the same time; the engine commits one at a time.
IMPORTS_AT_ONCE = 4
#: What a step lets gather before it starts with an incomplete group.
GATHER_SECONDS = 0.2
#: How long no connector was ready before the catalogs of the imported ones are written.
QUIET_SECONDS = 1.0


@dataclass(slots=True)
class Prepared:
    """One connector whose pack is read and has passed every check of its own."""

    endpoint: Any
    pack: Any
    receipts: tuple[Any, ...] = ()
    #: Whether the engine does not hold exactly this pack yet.
    changed: bool = False
    #: What a failed projection leaves for a server that somebody added at run time.
    projection_failure: Exception | None = None
    #: What the policy says about the source mappings of the pack.
    mappings: Sequence[Any] = ()

    @property
    def name(self) -> str:
        return str(self.endpoint.name)


@dataclass(slots=True)
class GroupImport:
    """One group on its way into the engine; a failure takes out one connector only."""

    onboarding: Any
    group: list[Prepared]
    failed: dict[str, Exception] = field(default_factory=dict)
    #: Several imports that find the authority near its end renew it once.
    renewing: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def bring_in(self) -> dict[str, Exception]:
        """Import the packs; return the connectors that did not get through."""
        return await self._run(self._read, self._register, self._import)

    async def store(self) -> dict[str, Exception]:
        """Write the catalogs and take the packs over; return those that failed."""
        await self._run(self._write_catalogs)
        await self._each(self._left(), self.onboarding.finish, READ_AT_ONCE)
        return self.failed

    async def _run(self, *steps: Callable[[], Awaitable[None]]) -> dict[str, Exception]:
        try:
            for step in steps:
                await step()
        except Exception as fault:  # the whole group, e.g. an unreachable engine
            logger.warning("a group of connectors is not imported", exc_info=True)
            self.failed |= dict.fromkeys((i.name for i in self._left()), fault)
        return self.failed

    def _left(self) -> list[Prepared]:
        return [item for item in self.group if item.name not in self.failed]

    async def _each(
        self,
        items: Iterable[Prepared],
        step: Callable[[Prepared], Awaitable[None]],
        at_once: int,
    ) -> None:
        """Run one step for several connectors; keep each one's own failure."""
        slots = asyncio.Semaphore(at_once)

        async def one(item: Prepared) -> None:
            async with slots:
                try:
                    await step(item)
                except Exception as fault:  # one connector must not stop the others
                    logger.debug("%s stopped", item.name, exc_info=True)
                    self.failed[item.name] = fault

        await asyncio.gather(*(one(item) for item in items))

    async def _read(self) -> None:
        """What the engine holds of each pack, before the group writes anything."""
        await self._each(self.group, self.onboarding.compare_head, READ_AT_ONCE)

    async def _register(self) -> None:
        """The registrations that an import needs; one that is long enough stays."""
        await self.onboarding.renew({i.name: i.endpoint.url for i in self._left()})

    async def _import(self) -> None:
        changed = [item for item in self._left() if item.changed]
        kept = [item for item in self._left() if not item.changed]
        if changed:
            decisions = self.onboarding.decide_imports([item.name for item in changed])
            components = await self.onboarding.published_components()

            async def step(item: Prepared) -> None:
                await self._ensure_authority()
                await self.onboarding.import_prepared(item, decisions, components)

            await self._each(changed, step, IMPORTS_AT_ONCE)
        await self._keep_receipt(kept)
        await self._each(kept, self.onboarding.keep_projection, READ_AT_ONCE)
        await self._each(self._left(), self.onboarding.take_over, READ_AT_ONCE)

    async def _keep_receipt(self, kept: list[Prepared]) -> None:
        """Renew the tenant's one receipt when it is old: one unchanged pack is enough."""
        for item in kept:
            await self._each([item], self.onboarding.keep_receipt, 1)
            if item.name not in self.failed:
                return

    async def _ensure_authority(self) -> None:
        """A long group outlives its graph authority (ARBORA-FLEET-R041.20)."""
        async with self.renewing:
            await self.onboarding.ensure_authority()

    async def _write_catalogs(self) -> None:
        """Catalogs and admission receipts, stored together (ARBORA-FLEET-R041.17)."""
        await self._ensure_authority()
        writes: list[CatalogWrite] = []

        async def build(item: Prepared) -> None:
            writes.append(self.onboarding.catalog_of(item))

        await self._each(self._left(), build, 1)
        refused = await self.onboarding.write_catalogs(writes)
        self.failed |= refused


#: An endpoint with its prepared pack, or with what stopped it.
_Read = tuple[Any, Prepared | None, Exception | None]
#: An endpoint, whether its pack changed, and what stopped it.
Outcome = tuple[Any, bool, Exception | None]


@dataclass(slots=True)
class _FleetImport:
    """One pass: the readers, the two steps, and the queues between them."""

    onboarding: Any
    endpoints: Sequence[Any]
    auth: Any
    imported_now: Callable[[list[Prepared]], None]
    readable: Callable[[list[Prepared]], None]
    ready: asyncio.Queue[_Read | None] = field(default_factory=asyncio.Queue)
    imported: asyncio.Queue[Prepared | None] = field(default_factory=asyncio.Queue)
    done: asyncio.Queue[list[Outcome] | None] = field(default_factory=asyncio.Queue)
    #: Set while the first step has nothing to import.
    idle: asyncio.Event = field(default_factory=asyncio.Event)
    imports_over: bool = False

    async def run(self) -> None:
        """Run the pass; ``None`` in a queue says that nothing more comes."""
        try:
            async with asyncio.TaskGroup() as steps:
                steps.create_task(self._read_all())
                steps.create_task(self._bring_in())
                steps.create_task(self._store())
        finally:
            self.done.put_nowait(None)

    async def _read_all(self) -> None:
        slots = asyncio.Semaphore(READ_AT_ONCE)
        await asyncio.gather(*(self._read(slots, item) for item in self.endpoints))
        self.ready.put_nowait(None)

    async def _read(self, slots: asyncio.Semaphore, endpoint: Any) -> None:
        item, fault = None, None
        try:
            # Not in a slot: servers that do not answer would hold up the others.
            await self.onboarding.answered(endpoint)
            async with slots:
                item = await self.onboarding.prepare(endpoint, auth=self.auth)
        except Exception as refusal:  # one connector must not stop the others
            logger.debug("%s is not ready", endpoint.name, exc_info=True)
            fault = refusal
        self.ready.put_nowait((endpoint, item, fault))

    async def _import(self, group: list[Prepared]) -> list[Outcome]:
        """Import a group and hand it on; return the connectors that it stopped."""
        failed = await self.onboarding.import_group(group) if group else {}
        through = [item for item in group if item.name not in failed]
        for item in through:
            self.imported.put_nowait(item)
        self.imported_now(through)
        return [(i.endpoint, False, failed[i.name]) for i in group if i.name in failed]

    async def _bring_in(self) -> None:
        await self._read_catalog()
        self.idle.set()
        async for batch in _groups(self.ready, len(self.endpoints)):
            self.idle.clear()
            stopped = [(e, False, fault) for e, item, fault in batch if item is None]
            stopped += await self._import([item for _, item, _ in batch if item])
            self.done.put_nowait(stopped)
            self.idle.set()
        self.imports_over = True
        self.imported.put_nowait(None)

    async def _read_catalog(self) -> None:
        """Read the recorded catalogs before the first write makes that expensive."""
        try:
            await self.onboarding.catalog_ledger().snapshot()
        except Exception:  # the first write reads them itself, or says why not
            logger.warning("the recorded catalogs are not read yet", exc_info=True)

    async def _quiet(self) -> None:
        """Wait until nothing was there to import for a while."""
        while not self.imports_over:
            await self.idle.wait()
            await asyncio.sleep(QUIET_SECONDS)
            if self.idle.is_set():
                return

    async def _store(self) -> None:
        async for group in _groups(self.imported, len(self.endpoints), self._quiet):
            self.readable(group)
            self.done.put_nowait([])
            failed = await self.onboarding.store_group(group)
            self.done.put_nowait(
                [
                    (i.endpoint, i.changed and i.name not in failed, failed.get(i.name))
                    for i in group
                ]
            )


async def import_fleet(
    onboarding: Any,
    endpoints: Sequence[Any],
    *,
    auth: Any,
    imported: Callable[[list[Prepared]], None] = lambda _group: None,
    readable: Callable[[list[Prepared]], None] = lambda _group: None,
) -> AsyncIterator[list[Outcome]]:
    """Onboard ``endpoints``; yield the outcomes of a group as soon as it is through.

    ``imported`` gets each group whose packs are in, ``readable`` those of all groups
    since the last time once nothing more can be imported: one read of the catalog then
    covers them, beside the write of their catalog graph. An empty outcome says that one
    of the two was called.
    """
    work = _FleetImport(onboarding, endpoints, auth, imported, readable)
    running = asyncio.create_task(work.run())
    try:
        while (outcomes := await work.done.get()) is not None:
            yield outcomes
        await running
    finally:
        running.cancel()


async def _gather() -> None:
    await asyncio.sleep(GATHER_SECONDS)


async def _groups[T](
    source: asyncio.Queue[T | None],
    most: int,
    gather: Callable[[], Awaitable[None]] = _gather,
) -> AsyncIterator[list[T]]:
    """Everything that is there, again and again, until ``None`` ends the queue."""
    ended = False
    while not ended and (first := await source.get()) is not None:
        if source.qsize() + 1 < most:
            await gather()
        group = [first]
        while not ended and not source.empty():
            item = source.get_nowait()
            if item is None:
                ended = True
            else:
                group.append(item)
        yield group
