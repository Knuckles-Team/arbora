"""Who gets the next place of a model (ARBORA-CAPACITY-R752.1).

The queue holds what waits in this process. A place that frees is given to the chosen one
directly: the run with the fewest requests under way comes first, then the earlier one.
A run counts together with every run below it.
"""

from __future__ import annotations

import asyncio
import itertools
import time
from collections import Counter
from collections.abc import Hashable, Mapping
from dataclasses import dataclass, field
from typing import Any

__all__ = ["Pool", "PlaceQueue", "Ticket"]


@dataclass(frozen=True, slots=True)
class Pool:
    """How many requests an endpoint may have now, and the group that it shares."""

    places: int
    group: Hashable
    group_places: int


@dataclass(eq=False, slots=True)
class Ticket:
    """One request that waits for a place, or holds one."""

    endpoint: str
    #: What counts as one in the line: the first run above the one that asks.
    root: Hashable
    number: int
    run: Hashable = None
    since: float = field(default_factory=time.monotonic)
    given: asyncio.Event = field(default_factory=asyncio.Event)


class PlaceQueue:
    """The places under way and the tickets that wait, for every endpoint of the process."""

    def __init__(self) -> None:
        self._numbers = itertools.count()
        self._pools: dict[str, Pool] = {}
        self._waiting: list[Ticket] = []
        self._held: dict[str, Counter[Hashable]] = {}

    def ticket(self, endpoint: str, run: Hashable, root: Hashable = None) -> Ticket:
        """A ticket for ``run`` below ``root``; a call outside of every run stands for itself."""
        number = next(self._numbers)
        one = next(filter(None, (root, run)), ("alone", number))
        return Ticket(endpoint, one, number, run)

    def set_pool(self, endpoint: str, pool: Pool) -> None:
        self._pools[endpoint] = pool

    def in_use(self, endpoint: str) -> int:
        return sum(self._held.get(endpoint, Counter()).values())

    def waiting(self, endpoint: str) -> list[Ticket]:
        """The tickets that wait for ``endpoint``, the next one first."""
        mine = [t for t in self._waiting if t.endpoint == endpoint]
        return sorted(mine, key=self._turn)

    def _turn(self, ticket: Ticket) -> tuple[int, int]:
        under_way = self._held.get(ticket.endpoint, Counter())[ticket.root]
        return under_way, ticket.number

    def wait(self, ticket: Ticket) -> None:
        """Line up; the place may be given at once."""
        ticket.given.clear()
        self._waiting.append(ticket)
        self.give()

    def give(self) -> None:
        """Give every place that is free to the ticket whose turn it is."""
        while (chosen := self._next()) is not None:
            self._waiting.remove(chosen)
            self._held.setdefault(chosen.endpoint, Counter())[chosen.root] += 1
            chosen.given.set()

    def _next(self) -> Ticket | None:
        fitting = [t for t in self._waiting if self._fits(self._pools[t.endpoint])(t)]
        return min(fitting, key=self._turn, default=None)

    def _fits(self, pool: Pool) -> Any:
        shared = sum(self.in_use(e) for e in self._sharing(pool.group))
        free_in_group = shared < pool.group_places
        return lambda t: free_in_group and self.in_use(t.endpoint) < pool.places

    def _sharing(self, group: Hashable) -> list[str]:
        return [e for e, pool in self._pools.items() if pool.group == group]

    def over(self, ticket: Ticket) -> bool:
        """Whether more are under way than the limit that was learned meanwhile allows."""
        return self.in_use(ticket.endpoint) > self._pools[ticket.endpoint].places

    def leave(self, ticket: Ticket) -> None:
        """Give the place back, or leave the line; the next one gets the place."""
        if ticket in self._waiting:
            self._waiting.remove(ticket)
        elif ticket.given.is_set():
            ticket.given.clear()
            held = self._held[ticket.endpoint]
            held[ticket.root] -= 1
            held += Counter()  # drops the runs without a request under way
        self.give()

    def line_of(self, run: Hashable) -> Mapping[str, Any] | None:
        """For which model a run waits, at which place in the line, and how long."""
        mine = [t for t in self._waiting if t.run == run]
        if not mine:
            return None
        first = min(mine, key=lambda ticket: ticket.number)
        return {
            "endpoint": first.endpoint,
            "position": self.waiting(first.endpoint).index(first) + 1,
            "waiting_ms": int((time.monotonic() - first.since) * 1000),
        }
