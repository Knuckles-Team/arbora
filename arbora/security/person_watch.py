"""One look at a person for all of their open connections (ARBORA-ACP-R001.11.17).

A change that this arbora makes is told here, so the next look reads again at once. A change
that another process or the identity provider makes has no event. It is found after the time
that the connection allows for a kept look.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .people import PeopleSlot, PersonRefused, person_since
from .person_reading import PersonReading

if TYPE_CHECKING:
    from arbora.core.settings import RuntimeConfig

__all__ = ["PersonWatch", "WatchedPeople", "person_watch"]

#: The people that are kept at most; more of them only cost another read.
_KEPT = 10_000


@dataclass(frozen=True)
class _Look:
    """What the directory said, or why it refused, and when it was asked."""

    asked_at: float
    changes: int
    said: PersonReading | PersonRefused


class PersonWatch:
    """The last look at each person, for one arbora process."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._changes = 0
        #: A listener has a loop of its own, and so its own looks.
        self._looks: dict[tuple[int, str], asyncio.Future[_Look]] = {}

    def changed(self) -> None:
        """Somebody's account, rights or sessions were changed here."""
        self._changes += 1

    async def reading(
        self, people: PeopleSlot, person: str, within_s: float
    ) -> PersonReading:
        """The state of ``person``, read again when the last look is too old."""
        key = id(asyncio.get_running_loop()), person
        kept = self._looks.get(key)
        if kept is None or (kept.done() and not self._counts(kept, within_s)):
            if len(self._looks) >= _KEPT:
                self._looks.clear()
            kept = asyncio.ensure_future(self._look(people, person))
            self._looks[key] = kept
        said = (await asyncio.shield(kept)).said
        if isinstance(said, PersonRefused):
            raise PersonRefused(said.code)
        return said

    def _counts(self, kept: asyncio.Future[_Look], within_s: float) -> bool:
        if kept.cancelled() or kept.exception() is not None:
            return False
        look = kept.result()
        fresh = self._clock() - look.asked_at < within_s
        return fresh and look.changes == self._changes

    async def _look(self, people: PeopleSlot, person: str) -> _Look:
        now, changes = self._clock(), self._changes
        try:
            return _Look(now, changes, await people.directory().reading(person))
        except PersonRefused as refused:
            return _Look(now, changes, refused)


@dataclass(frozen=True)
class WatchedPeople:
    """The directory for connections that stay open: they share each look."""

    people: PeopleSlot
    watch: PersonWatch
    within_s: float

    @property
    def bound(self) -> bool:
        return self.people.bound

    async def standing_since(self, principal: str, started: int) -> Any:
        """The person for work that began at ``started``, as ``PeopleSlot`` answers it."""
        reading = await self.watch.reading(self.people, principal, self.within_s)
        return person_since(reading, started)


def person_watch(config: RuntimeConfig) -> PersonWatch:
    """The one watch of this host."""
    watch: PersonWatch = config.owned("person_watch", PersonWatch)
    return watch
