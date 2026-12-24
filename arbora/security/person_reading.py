"""One read of a person for the decisions of one request (ARBORA-IDENTITY-R009.8).

The read gives the state of the account, from when on tokens count, and the rights
together. It begins after the token of the request was verified. It belongs to this request,
person, tenant and token: it is taken once, and nothing else can find it. A decision after
any wait reads again.
"""

from __future__ import annotations

import time
from collections.abc import Awaitable, Callable, Iterable, Mapping, MutableMapping
from dataclasses import dataclass
from typing import Any

from .token_age import Cutoff

__all__ = [
    "PersonReading",
    "PresentRights",
    "RightsWithdrawn",
    "keep_for_request",
    "require_present_rights",
    "take_for_request",
]

#: Where the request keeps it between its first door and the one that names the person.
_KEY = "arbora.person_reading"
#: A request that waited longer than this in between reads again.
RIGHT_AWAY_S = 1.0


@dataclass(frozen=True, slots=True)
class PersonReading:
    """What the engine said about one person at one moment."""

    principal: str
    cutoff: Cutoff
    person: Any
    #: The token and the tenant of the request, and when the read began.
    token: str
    tenant: str
    began: float

    def serves(self, token: str, tenant: str) -> bool:
        """Whether a decision about this token may still rest on it."""
        same = (self.token, self.tenant) == (token, tenant)
        return same and 0 <= time.monotonic() - self.began <= RIGHT_AWAY_S


def keep_for_request(scope: Mapping[str, Any], reading: PersonReading) -> None:
    """Hand the read on inside its own request; without one it is dropped."""
    if isinstance(scope, MutableMapping):
        scope[_KEY] = reading


def take_for_request(
    scope: Mapping[str, Any], token: str, tenant: str
) -> PersonReading | None:
    """The read of this request, once; ``None`` for another token or after a wait."""
    if not isinstance(scope, MutableMapping):
        return None
    reading = scope.pop(_KEY, None)
    if isinstance(reading, PersonReading) and reading.serves(token, tenant):
        return reading
    return None


class RightsWithdrawn(PermissionError):
    """The person of a running request lost a right of the request, or nobody can say."""


class PresentRights:
    """Asks the engine again, after any wait, whether a person still holds their rights.

    The request that named the person has it. What the request does later, for example a
    step of a plan, a call that waited in a queue or a batch of a sync, asks here first.
    """

    def __init__(
        self, held: Iterable[str], read: Callable[[], Awaitable[Iterable[str]]]
    ) -> None:
        self._held = frozenset(held)
        self._read = read
        self._known_at = time.monotonic()

    async def require(self) -> None:
        """Return at once when the last read serves; else read.

        Raises:
            RightsWithdrawn: a right that the request was admitted with is gone.
            PersonRefused: the person is locked out, or the engine does not answer.
        """
        began = time.monotonic()
        if began - self._known_at <= RIGHT_AWAY_S:
            return
        if self._held - await self._now():
            raise RightsWithdrawn("a right of this person was withdrawn")
        self._known_at = began

    async def _now(self) -> frozenset[str]:
        try:
            return frozenset(await self._read())
        except PermissionError:
            raise
        except Exception as exc:
            raise RightsWithdrawn("the rights of this person are unknown") from exc


async def require_present_rights(session: Any) -> None:
    """:meth:`PresentRights.require` for the person of ``session``, if it has one."""
    present = getattr(getattr(session, "actor", None), "present_rights", None)
    if present is not None:
        await present.require()
