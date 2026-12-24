"""Bring the packs of a whole fleet into the engine together (ARBORA-FLEET-R041.17.4).

Connectors are read and checked at the same time. Two steps follow. The first takes every
connector that is ready: it reads what they need, the policy judges all of their imports at
once, and the packs are imported. The next connectors that are ready do not wait for it, so a
slow connector delays nobody; all of them share the places for imports. The second takes
every connector whose pack is in: their catalogs and receipts share one write, beside the
imports.
A connector that met a passing fault is tried again after a moment, three times in all.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Collection,
    Iterable,
    Sequence,
)
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from arbora.fleet.catalog_write import CatalogWrite
from arbora.fleet.onboarding_steps import ServerNotAnswering
from arbora.semantic_content import ImportTerms, PackHeadMoved

logger = logging.getLogger(__name__)

__all__ = ["GroupImport", "Prepared", "import_fleet"]

#: How many connectors are read at the same time.
READ_AT_ONCE = 32
#: How many packs a pass imports at the same time; the engine joins so many in one commit.
IMPORTS_AT_ONCE = 16
#: What a step lets gather before it starts with an incomplete group.
GATHER_SECONDS = 0.2
#: How long no connector was ready before the catalog is read with the imported ones.
QUIET_SECONDS = 0.5
#: Refusals of the engine that a moment later may be gone. An unclassified one is here,
#: since it can hide one of the others. A changed pack head is not: the next pass
#: reads it and checks again.
PASSING_FAULTS = frozenset({"WRITE_CONFLICT", "UNAVAILABLE", "INTERNAL"})


@dataclass(slots=True)
class Prepared:
    """One connector whose pack is read and has passed every check of its own."""

    endpoint: Any
    pack: Any
    receipts: tuple[Any, ...] = ()
    #: Whether the engine does not hold exactly this pack yet.
    changed: bool = False
    #: Whether this pass has sent the pack, even if the answer was lost.
    sent: bool = False
    #: The release evidence that the pack was read under.
    evidence: str = ""
    #: The head that the import is judged against, and the tries that are left.
    terms: ImportTerms = field(default_factory=ImportTerms)
    #: What a failed projection leaves for a server that somebody added at run time.
    projection_failure: Exception | None = None
    #: What the policy says about the source mappings of the pack.
    mappings: Sequence[Any] = ()
    #: The places for imports; all connectors of a pass share them.
    places: asyncio.Semaphore = field(default_factory=partial(asyncio.Semaphore, 1))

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
        await self._each(self.group, self._compare, READ_AT_ONCE)

    async def _compare(self, item: Prepared) -> None:
        """Read the head; after a lost answer it says whether to send the pack again.

        Then the head is this pack, or still the one that was judged. Any other head,
        and one that can not be read, waits for the next pass.
        """
        judged, tries = item.terms.head, item.terms.pauses
        if item.sent:
            item.terms.pauses = []
        await self.onboarding.compare_head(item)
        if item.sent and item.changed and item.terms.head != judged:
            raise PackHeadMoved(f"{item.name}: another pack arrived meanwhile")
        item.terms.pauses = tries

    async def _register(self) -> None:
        """The registrations that an import needs; one that is long enough stays.

        A server that the engine does not register stops alone, until the next pass.
        """
        await self.onboarding.renew(
            {i.name: i.endpoint.url for i in self._left()}, refused=self.failed
        )

    async def _import(self) -> None:
        changed = [item for item in self._left() if item.changed]
        kept = [item for item in self._left() if not item.changed]
        if changed:
            decisions = self.onboarding.decide_imports([item.name for item in changed])
            components = await self.onboarding.published_components()
            _try_approved_once(changed, getattr(decisions, "approved", ()))

            async def step(item: Prepared) -> None:
                async with item.places:
                    await self._ensure_authority()
                    item.sent = True
                    await self.onboarding.import_prepared(item, decisions, components)

            await self._each(changed, step, len(changed))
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


def _try_approved_once(items: Iterable[Prepared], approved: Collection[str]) -> None:
    """An approval is good for one import, so nothing repeats that one."""
    for item in items:
        if item.name in approved:
            item.terms.close()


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
    #: The imported ones again, for the read of the catalog.
    shown: asyncio.Queue[Prepared | None] = field(default_factory=asyncio.Queue)
    done: asyncio.Queue[list[Outcome] | None] = field(default_factory=asyncio.Queue)
    #: Set while no group is on its way through the first step.
    idle: asyncio.Event = field(default_factory=asyncio.Event)
    importing: int = 0
    places: asyncio.Semaphore = field(
        default_factory=lambda: asyncio.Semaphore(IMPORTS_AT_ONCE)
    )
    imports_over: bool = False
    #: The servers that did not answer at first, and set once only they are left.
    silent: set[str] = field(default_factory=set)
    others_over: asyncio.Event = field(default_factory=asyncio.Event)
    #: The connectors that are neither imported nor stopped yet.
    open: set[str] = field(init=False)

    def __post_init__(self) -> None:
        self.open = {str(item.name) for item in self.endpoints}
        if not self.open:
            self.ready.put_nowait(None)

    async def run(self) -> None:
        """Run the pass; ``None`` in a queue says that nothing more comes."""
        try:
            async with asyncio.TaskGroup() as steps:
                steps.create_task(self._read_all())
                steps.create_task(self._bring_in())
                steps.create_task(self._store())
                steps.create_task(self._show())
        finally:
            self.done.put_nowait(None)

    async def _read_all(self) -> None:
        slots = asyncio.Semaphore(READ_AT_ONCE)
        await asyncio.gather(*(self._read(slots, item) for item in self.endpoints))

    async def _read(self, slots: asyncio.Semaphore, endpoint: Any) -> None:
        item, fault = None, None
        try:
            # Not in a slot: servers that do not answer would hold up the others.
            await self._answer_of(endpoint)
            async with slots:
                item = await self.onboarding.prepare(endpoint, auth=self.auth)
        except Exception as refusal:  # one connector must not stop the others
            logger.debug("%s is not ready", endpoint.name, exc_info=True)
            fault = refusal
        self.ready.put_nowait((endpoint, item, fault))

    async def _answer_of(self, endpoint: Any) -> None:
        """Wait for a server as long as this pass has others to work on.

        A server that answers late joins this pass. One that is still silent when the
        others are through gets a pass of its own as soon as it answers.
        """
        if await self.onboarding.answered(endpoint):
            return
        self.silent.add(str(endpoint.name))
        self._see_who_is_left()
        late = asyncio.create_task(self.onboarding.answers_later(endpoint))
        over = asyncio.create_task(self.others_over.wait())
        try:
            await asyncio.wait({late, over}, return_when=asyncio.FIRST_COMPLETED)
            if not late.done() or not late.result():
                raise ServerNotAnswering(endpoint.name)
            self.silent.discard(str(endpoint.name))
        finally:
            late.cancel()
            over.cancel()

    def _see_who_is_left(self) -> None:
        if self.open <= self.silent:
            self.others_over.set()

    async def _import(self, group: list[Prepared]) -> list[Outcome]:
        """Import a group and hand it on; return the connectors that it stopped."""
        self._share_places(group)
        failed = await self.onboarding.import_group(group) if group else {}
        self._hand_on([item for item in group if item.name not in failed])
        return [
            (item.endpoint, False, failed[item.name])
            for item in group
            if item.name in failed and not self._again(item, failed[item.name])
        ]

    def _hand_on(self, through: list[Prepared]) -> None:
        for item in through:
            self.imported.put_nowait(item)
            self.shown.put_nowait(item)
        self.imported_now(through)
        self._settle(item.name for item in through)

    def _settle(self, names: Iterable[str]) -> None:
        """These connectors are imported or stopped; after the last one nothing comes."""
        left = bool(self.open)
        self.open.difference_update(names)
        self._see_who_is_left()
        if left and not self.open:
            self.ready.put_nowait(None)

    def _again(self, item: Prepared, fault: Exception | None) -> bool:
        """Whether a passing fault stopped it; then it joins a later group."""
        pause = item.terms.next_pause() if _passes(fault) else None
        if pause is None:
            return False
        ready = partial(self.ready.put_nowait, (item.endpoint, item, None))
        asyncio.get_running_loop().call_later(pause, ready)
        return True

    async def _bring_in(self) -> None:
        await self._read_catalog()
        self.idle.set()
        async with asyncio.TaskGroup() as groups:
            async for batch in _groups(self.ready, len(self.endpoints)):
                self.idle.clear()
                self.importing += 1
                groups.create_task(self._take(batch))
        self.imports_over = True
        self.imported.put_nowait(None)
        self.shown.put_nowait(None)

    async def _take(self, batch: list[_Read]) -> None:
        stopped = [(e, False, fault) for e, item, fault in batch if item is None]
        group = [item for _, item, _ in batch if item]
        stopped += await self._import(group)
        self.done.put_nowait(stopped)
        self._settle(endpoint.name for endpoint, _, _ in stopped)
        self._over()

    def _share_places(self, group: list[Prepared]) -> None:
        for item in group:
            item.places = self.places

    def _over(self) -> None:
        self.importing -= 1
        if not self.importing:
            self.idle.set()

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

    async def _show(self) -> None:
        """Have the catalog read: once for all groups that came close together."""
        async for group in _groups(self.shown, len(self.endpoints), self._quiet):
            self.readable(group)
            self.done.put_nowait([])

    async def _store(self) -> None:
        async for group in _groups(self.imported, len(self.endpoints)):
            failed = await _repeated(self.onboarding.store_group, group)
            self.done.put_nowait(
                [
                    (i.endpoint, i.sent and i.name not in failed, failed.get(i.name))
                    for i in group
                ]
            )


def _passes(fault: Exception | None) -> bool:
    code = getattr(fault, "code", "")
    return isinstance(fault, ConnectionError) or code in PASSING_FAULTS


async def _repeated(
    step: Callable[[list[Prepared]], Awaitable[dict[str, Exception]]],
    group: list[Prepared],
) -> dict[str, Exception]:
    """Run ``step``, and again for the connectors that a passing fault stopped.

    The step starts from what the engine holds then, so nothing is sent twice.
    """
    failed = await step(group) if group else {}
    pauses = iter(ImportTerms().next_pause, None)
    while again := [item for item in group if _passes(failed.get(item.name))]:
        pause = next(pauses, None)
        if pause is None:
            break
        await asyncio.sleep(pause)
        kept = {k: v for k, v in failed.items() if not _passes(v)}
        failed = kept | await step(again)
    return failed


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
    covers them. An empty outcome says that one of the two was called.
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
