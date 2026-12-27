"""Why a connection of a coding session ended, said to its client (ARBORA-ACP-R001.11.17).

A connection can stay open for a working day. Its person may lose their account or a right
in that time, their sign-in may end, or a limit may be reached. The client reads the reason
as the last message, and no later one can change it.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Mapping
from types import SimpleNamespace
from typing import Any

from arbora.a2a.stream_standing import Admitted, stream_standing
from arbora.security.people import PersonRefused, directory_people
from arbora.security.person_watch import WatchedPeople, person_watch
from arbora.security.session import SessionExpiredError

from .limits import AcpLimits

__all__ = ["ENDED", "last_message", "over", "person_standing", "watched", "why_ended"]

ENDED = "_connection/ended"
_NOT_NOW = "IDENTITY_UNAVAILABLE"
_SIGN_IN_ENDED = "The sign-in of this connection ended. Connect again."


def person_standing(config: Any, authority: Any) -> Admitted:
    """Asks whether the person of ``authority`` still has the rights they came with.

    All connections of a person share one look at the directory.
    """
    people = WatchedPeople(
        directory_people(config),
        person_watch(config),
        AcpLimits.from_config().person_check_seconds,
    )
    return stream_standing(people, SimpleNamespace(session=authority))


async def _ask(standing: Admitted) -> None:
    try:
        await standing()
    except PersonRefused as refused:
        if refused.code != _NOT_NOW:  # An engine away for a moment ends no work.
            raise


async def watched(
    current: Callable[[], float],
    standing: Admitted,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> None:
    """Raise once the connection has to end; ``current`` raises or gives the time left."""
    while True:
        await sleep(min(1.0, max(0.01, current())))
        current()
        await _ask(standing)


def over(limit: str) -> dict[str, str]:
    """A limit ended the connection; ``limit`` is the name of its setting."""
    return {"reason": "limit_reached", "setting": AcpLimits.setting(limit)}


def why_ended(error: BaseException, *, lifetime_over: bool) -> dict[str, str]:
    """The reason for the client; an unknown one tells nothing of arbora."""
    if isinstance(error, PersonRefused):
        return {"reason": error.code, "message": error.sentence}
    if isinstance(error, SessionExpiredError):
        return {"reason": "sign_in_ended", "message": _SIGN_IN_ENDED}
    if isinstance(error, TimeoutError):
        return over("session_seconds" if lifetime_over else "session_idle_seconds")
    return {"reason": "connection_closed"}


def last_message(said: Mapping[str, str]) -> bytes:
    """The frame that ends a connection, as a notice that needs no answer."""
    notice = {"jsonrpc": "2.0", "method": ENDED, "params": dict(said)}
    return b"event: message\ndata: " + json.dumps(notice).encode() + b"\n\n"
