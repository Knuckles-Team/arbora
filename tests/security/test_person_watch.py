"""All connections of a person share one look at the directory (ARBORA-ACP-R001.11.17)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.security.people import PeopleSlot, PersonRefused
from arbora.security.person_reading import PersonReading
from arbora.security.person_watch import PersonWatch, WatchedPeople
from arbora.security.token_age import Cutoff

pytestmark = pytest.mark.spec("ARBORA-ACP-R001.11.17")


class _Directory:
    """Counts how often it is asked, and refuses whom a test disabled."""

    def __init__(self) -> None:
        self.asked: list[str] = []
        self.disabled = False
        self.cutoff = Cutoff()

    async def reading(self, principal: str) -> PersonReading:
        self.asked.append(principal)
        await asyncio.sleep(0)
        if self.disabled:
            raise PersonRefused("PERSON_REFUSED")
        person = SimpleNamespace(scopes=("kg:read",))
        return PersonReading(principal, self.cutoff, person, "", "t", 0.0)


def _people(within_s: float = 5) -> tuple[_Directory, list[float], WatchedPeople]:
    now, directory, slot = [100.0], _Directory(), PeopleSlot()
    slot.bind(directory)  # type: ignore[arg-type]
    return directory, now, WatchedPeople(slot, PersonWatch(lambda: now[0]), within_s)


async def test_many_connections_of_one_person_ask_once_in_the_set_time() -> None:
    directory, now, people = _people()

    async def ask_all(who: str) -> None:
        await asyncio.gather(*(people.standing_since(who, 1) for _ in range(20)))

    await ask_all("ann")
    now[0] += 4.9
    await ask_all("ann")
    assert directory.asked == ["ann"]
    await ask_all("bob")
    now[0] += 0.2
    await ask_all("ann")
    assert directory.asked == ["ann", "bob", "ann"]


async def test_a_change_made_here_counts_at_the_next_look() -> None:
    directory, _now, people = _people()
    await people.standing_since("ann", 1)
    directory.disabled = True
    await people.standing_since("ann", 1)  # Another process did it: not known yet.
    people.watch.changed()
    for _ in range(2):
        with pytest.raises(PersonRefused) as refused:
            await people.standing_since("ann", 1)
        assert refused.value.code == "PERSON_REFUSED"
    assert len(directory.asked) == 2


async def test_the_end_of_all_sessions_is_judged_for_each_connection() -> None:
    directory, _now, people = _people()
    directory.cutoff = Cutoff(tokens=1000, everywhere=1000)
    with pytest.raises(PersonRefused) as refused:
        await people.standing_since("ann", 900)
    assert refused.value.code == "TOKEN_SUPERSEDED"
    assert (await people.standing_since("ann", 5000)).scopes == ("kg:read",)
    assert len(directory.asked) == 1


async def test_a_look_that_was_broken_off_is_made_again() -> None:
    directory, _now, people = _people()
    first: Any = asyncio.create_task(people.standing_since("ann", 1))
    await asyncio.sleep(0)
    first.cancel()
    await asyncio.gather(first, return_exceptions=True)
    assert (await people.standing_since("ann", 1)).scopes == ("kg:read",)
    assert directory.asked == ["ann"]
