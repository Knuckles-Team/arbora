"""Whether the person who opened an event stream may still read it (ARBORA-A2A-R001.4.1).

A request is admitted once, and a stream can stay open for hours after that.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from typing import Any

from arbora.security.people import PeopleSlot, PersonRefused

__all__ = ["Admitted", "stream_standing"]

#: Raises :class:`~arbora.security.people.PersonRefused` once the stream has to end.
Admitted = Callable[[], Awaitable[None]]


async def _always() -> None:
    """A service and a host without a directory of people have no person to ask about."""


def stream_standing(
    people: PeopleSlot, caller: Any, *, clock: Callable[[], float] = time.time
) -> Admitted:
    """Ask the directory now: the account, its sessions, and the rights it had at first."""
    person = "" if caller is None else str(caller.session.actor.person_id)
    if not (person and people.bound):
        return _always
    started, rights = int(clock()), set[str]()

    async def admitted() -> None:
        now = set((await people.standing(person)).scopes)
        if await people.sessions_ended(person, started) or rights - now:
            raise PersonRefused("TOKEN_SUPERSEDED")
        rights.update(now if not rights else ())

    return admitted
