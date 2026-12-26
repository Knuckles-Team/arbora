"""The account of each tree of agents that has a budget (ARBORA-A2A-R043.4).

One record per tree stands in the engine, written with its compare-and-set. So the requests
of all processes are in one order, and a restart finds what was used. Arbora's process keeps
the record private to itself, so no person and no agent can write it.

A model request reserves what it can use, and nothing is sent before the reservation is
stored. When it does not fit, the request waits for the open ones of the tree. The rest of a
request that used less then has room for it. When none is open any more the budget is used
up, and no further request of the tree starts. A reservation whose run has ended, or lost
its lease, counts as used in full: nobody knows what the model did.

A record that can not be read is no budget without a limit. The request does not start.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from medulla.client import EngineResponseError

from arbora import work_items
from arbora.core.process_kv import ProcessKv
from arbora.core.run_end import RunEnd, RunEnded
from arbora.core.tree_budget import Account, Amount, Holder, Reservation, TreeBudget
from arbora.core.work_item_errors import WorkItemBackendUnavailable

__all__ = ["BUDGETS_NAMESPACE", "TreeBudgets"]

logger = logging.getLogger(__name__)

BUDGETS_NAMESPACE = "agents.budget"
#: How often a write is tried that others overtook, or that got no answer.
_WRITE_TRIES = 40
#: The longest of the random waits between two tries, in seconds.
_LONGEST_WAIT_S = 0.25
#: How often a waiting request looks whether the open ones left room for it.
_LOOK_S = 0.5
_CHANCE = random.SystemRandom()
_NOTHING = Amount()
_HELD = frozenset({"leased", "running"})
#: What can go wrong with one question to the engine and not with the next one.
_NO_ANSWER = (OSError, EngineResponseError, WorkItemBackendUnavailable)

Change = Callable[[Account], Account]


def _not_known(why: str) -> RunEnded:
    return RunEnded(RunEnd.BUDGET_NOT_KNOWN, detail=why)


@dataclass(slots=True)
class _Later:
    """What this process still has to write about one tree."""

    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    #: Requests that wait for room, in the order in which they came.
    line: asyncio.Lock = field(default_factory=asyncio.Lock)
    #: How many tasks change the account now.
    users: int = 0
    #: The time of tools since the last request; the use of the next one takes it along.
    seconds: float = 0.0
    #: The use of requests by the id of their reservation, with their output tokens.
    used: dict[str, tuple[Amount, int]] = field(default_factory=dict)

    def into(self, account: Account) -> Account:
        for name, (used, output) in self.used.items():
            account = account.settled(name, used, output)
        return account


def _with_a_lease(account: Account) -> set[Holder]:
    """The runs that hold a reservation.

    Work without an item (``OwnTree``) lives in the process that asks, so it is no question.
    """
    holders = {one.holder for one in account.open.values()}
    return {holder for holder in holders if holder.item_id}


class TreeBudgets:
    """Reserves and settles in the accounts of the tenant of the verified session."""

    def __init__(
        self,
        engine_of: Callable[[], Any],
        *,
        pause: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._engine_of, self._pause, self._clock = engine_of, pause, clock
        self._records = ProcessKv(engine_of, BUDGETS_NAMESPACE)
        #: By the id of the first run, which is the key of the record too.
        self._later: defaultdict[str, _Later] = defaultdict(_Later)

    async def open(
        self,
        run_id: str,
        budget: TreeBudget,
        used: Account | None = None,
        early: Amount = _NOTHING,
    ) -> None:
        """Begin the account of the tree of ``run_id``; one that is there stays.

        ``used`` is the account of an ended tree, whose whole use counts for this one too.
        ``early`` is what was used for the tree before it had an account.
        """
        account = Account(budget) if used is None else used.goes_on(budget)
        if not await self._begun(run_id, account.also(early)):
            await self._also(run_id, early)
        await self.read(run_id)

    async def _begun(self, run_id: str, account: Account) -> bool:
        """Whether ``account`` is the new one of the tree; one that is there stays."""
        if await self._records.get(run_id) is not None:
            return False
        return bool(await self._records.cas(run_id, 0, account.record()))

    async def _also(self, run_id: str, early: Amount) -> None:
        if early:
            await self._change(run_id, lambda now: now.also(early))

    async def read(self, root: str) -> Account:
        """The account as it is now.

        Raises:
            RunEnded: there is none, or it can not be read.
        """
        return (await self._read(root))[0]

    async def _read(self, root: str) -> tuple[Account, int]:
        found = await self._records.get(root)
        if found is None:
            raise _not_known("the account of the tree is gone")
        try:
            return Account.of_record(found[0]), found[1]
        except ValueError as broken:
            raise _not_known(str(broken)) from broken

    async def reserve(self, root: str, new: Reservation) -> None:
        """Hold ``new`` for one request, which may start when this returns.

        Raises:
            RunEnded: the budget of the tree is used up, or its account is not known.
        """
        if await self._reserved(root, new, frozenset()):
            return
        # One request of this process looks for the others, which stand in line behind it.
        with self._using(root) as later:
            async with later.line:
                while not await self._reserved(root, new, frozenset()):
                    dead = await self._dead(await self._as_it_is(root))
                    if dead and await self._reserved(root, new, dead):
                        return
                    await self._pause(_LOOK_S)

    async def _reserved(
        self, root: str, new: Reservation, dead: frozenset[Holder]
    ) -> bool:
        """Whether ``new`` is held; ``False`` while open requests may leave room for it."""

        def hold(now: Account) -> Account:
            now = now.without(dead | now.earlier_of(new.holder))
            if now.used_up or new.id in now.open:
                return now
            limit = now.lacks(new.amount)
            if not limit:
                return now.reserved(new)
            return now if now.open else now.refused(limit)

        after = await self._change(root, hold)
        if after.used_up:
            raise RunEnded(RunEnd.BUDGET_USED_UP, detail=f"{after.used_up} used up")
        return new.id in after.open

    async def _as_it_is(self, root: str) -> Account:
        return await self._change(root, lambda account: account)

    async def settle(self, root: str, name: str, used: Amount, output: int = 0) -> None:
        """Write what the request of ``name`` used.

        A write that fails is done with the next one of this process. Until then the
        reservation stays, so the tree never seems to have used less.
        """
        later = self._later[root]
        used, later.seconds = used.plus(Amount(seconds=later.seconds)), 0.0
        later.used[name] = (used, output)
        try:
            await self._as_it_is(root)
        except RunEnded as failed:
            logger.warning("the use of a request is not written yet: %s", failed)

    def worked(self, root: str, seconds: float) -> None:
        """Add the time of a tool; it is written with the use of the next request."""
        self._later[root].seconds += seconds

    async def raise_to(self, root: str, more: TreeBudget) -> Account:
        """Give the tree a higher budget.

        Raises:
            ValueError: it does not raise the budget; the text is the part that does not.
        """
        raised = (await self.read(root)).budget.raised_by(more)

        def higher(now: Account) -> Account:
            # A write that got no answer is there already.
            return now if now.budget == raised and not now.used_up else now.raised(more)

        return await self._change(root, higher)

    async def _change(self, root: str, change: Change) -> Account:
        """Write what ``change`` makes of the account; one that stays is not written."""
        with self._using(root) as later:
            async with later.lock:
                return await self._changed(root, later, change)

    @contextmanager
    def _using(self, root: str) -> Iterator[_Later]:
        """What is left to write; it is forgotten when nobody needs it any more."""
        later = self._later[root]
        later.users += 1
        try:
            yield later
        finally:
            later.users -= 1
            if not (later.users or later.used or later.seconds):
                self._later.pop(root, None)

    async def _changed(self, root: str, later: _Later, change: Change) -> Account:
        for attempt in range(_WRITE_TRIES):
            try:
                after = await self._changed_once(root, later, change)
            except _NO_ANSWER:
                logger.warning("the account of a tree had no answer", exc_info=True)
                after = None
            if after is not None:
                return after
            await self._wait(attempt)
        raise _not_known("the account of the tree could not be written")

    async def _changed_once(
        self, root: str, later: _Later, change: Change
    ) -> Account | None:
        """The account after ``change``; ``None`` when another process was faster."""
        before, version = await self._read(root)
        written = frozenset(later.used)
        after = change(later.into(before))
        if after != before and not await self._records.cas(
            root, version, after.record()
        ):
            return None
        for name in written:
            del later.used[name]
        return after

    async def _dead(self, account: Account) -> frozenset[Holder]:
        """The runs with open reservations that ended, or that lost their lease."""
        holders = _with_a_lease(account)
        works = await asyncio.gather(*map(self._works, holders))
        return frozenset(
            holder for holder, alive in zip(holders, works, strict=True) if not alive
        )

    async def _works(self, holder: Holder) -> bool:
        """Whether the run still holds its lease; it does while nobody can say."""
        try:
            item = await asyncio.to_thread(self._item, holder.item_id) or {}
        except _NO_ANSWER:
            logger.warning("the lease of a run could not be read", exc_info=True)
            return True
        until = item.get("lease_expires_at_ms")
        passed = until is not None and until <= self._clock() * 1000
        return item.get("status") in _HELD and not passed

    def _item(self, item_id: str) -> Any:
        return work_items.get_work_item(work_items.own_runs(self._engine_of()), item_id)

    async def _wait(self, attempt: int) -> None:
        """A random wait, so that two processes do not meet again and again."""
        longest = min(_LONGEST_WAIT_S, 0.01 * 2 ** min(attempt, 5))
        await self._pause(_CHANCE.uniform(0, longest))
