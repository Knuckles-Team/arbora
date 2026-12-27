"""One read of a person for the decisions of one request (ARBORA-IDENTITY-R009.8).

The read gives the state of the account, from when on tokens count, and the rights
together. It begins after the token of the request was verified. It belongs to this request,
person, tenant and token: it is taken once, and nothing else can find it. A decision after
any wait reads again.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import (
    Awaitable,
    Callable,
    Iterable,
    Mapping,
    MutableMapping,
    Sequence,
)
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from .token_age import Cutoff

__all__ = [
    "PersonReading",
    "RIGHTS_EDGES",
    "RIGHTS_TERMINALS",
    "PresentRights",
    "RightsEvent",
    "RightsState",
    "RightsWithdrawn",
    "at_one_moment",
    "held_by",
    "keep_for_request",
    "require_present_rights",
    "rights_transition",
    "take_for_request",
]

logger = logging.getLogger(__name__)
#: Where the request keeps it between its first door and the one that names the person.
_KEY = "arbora.person_reading"
#: A request that waited longer than this in between reads again.
RIGHT_AWAY_S = 1.0
#: From the start of the first part to the end of the last one, at most. It is the time in
#: which the engine itself lets a verified sign-in stand, so a busy engine turns nobody away.
ONE_MOMENT_S = 5.0
#: How often the parts of one person are read until they are from one moment.
_TOGETHER_TRIES = 3
_APART = "the parts of a person were read too far apart"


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


async def at_one_moment(*reads: Callable[[], Awaitable[Any]]) -> list[Any]:
    """The answers of ``reads``, or their faults, all from about the same moment.

    An answer tells the state at some moment after its read began. A slow or repeated read
    can therefore be old when the last one ends, and a right that was taken meanwhile would
    be missed. So each read that began too long before that end is made again; when that
    does not help, it counts as unread.
    """
    parts = _Parts(reads)
    older = list(range(len(reads)))
    for _ in range(_TOGETHER_TRIES):
        await asyncio.gather(*(parts.ask(number) for number in older))
        older = parts.older()
        if not older or parts.has_fault():
            return parts.answers
    logger.warning(
        "%s: %.2f s, at most %.2f s count", _APART, parts.took(), ONE_MOMENT_S
    )
    for number in older:
        parts.answers[number] = RuntimeError(_APART)
    return parts.answers


class _Parts:
    """What each read of one person answered, when it began and when it ended."""

    def __init__(self, reads: Sequence[Callable[[], Awaitable[Any]]]) -> None:
        self._reads = reads
        self._began = [0.0] * len(reads)
        self._ended = [0.0] * len(reads)
        self.answers: list[Any] = [None] * len(reads)

    async def ask(self, number: int) -> None:
        self._began[number] = time.monotonic()
        asked = (self._reads[number](),)
        (self.answers[number],) = await asyncio.gather(*asked, return_exceptions=True)
        self._ended[number] = time.monotonic()

    def older(self) -> list[int]:
        """The reads that began too long before the last one ended."""
        first = max(self._ended) - ONE_MOMENT_S
        return [number for number, began in enumerate(self._began) if began < first]

    def took(self) -> float:
        """The time from the start of the oldest read that is left to the last end."""
        return max(self._ended) - min(self._began)

    def has_fault(self) -> bool:
        return any(isinstance(answer, BaseException) for answer in self.answers)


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


class RightsState(StrEnum):
    """What is known of the rights with which a running request was admitted."""

    HELD = "held"
    UNKNOWN = "unknown"
    ENDED = "ended"


class RightsEvent(StrEnum):
    """What a read of the person answered."""

    CONFIRMED = "confirmed"
    UNANSWERED = "unanswered"
    LOST = "lost"


_R, _RE = RightsState, RightsEvent
RIGHTS_INITIAL = _R.HELD
#: A right that comes back serves the next request, never the one that lost it.
RIGHTS_TERMINALS = (_R.ENDED,)
RIGHTS_EDGES: Mapping[tuple[RightsState, RightsEvent], RightsState] = MappingProxyType(
    {
        (_R.HELD, _RE.CONFIRMED): _R.HELD,
        (_R.HELD, _RE.UNANSWERED): _R.UNKNOWN,
        (_R.HELD, _RE.LOST): _R.ENDED,
        (_R.UNKNOWN, _RE.CONFIRMED): _R.HELD,
        (_R.UNKNOWN, _RE.UNANSWERED): _R.UNKNOWN,
        (_R.UNKNOWN, _RE.LOST): _R.ENDED,
    }
)


class RightsWithdrawn(PermissionError):
    """The request goes no further: a right is gone, or nobody can say."""

    code = "RIGHTS_WITHDRAWN"
    machine = "request_rights"

    def __init__(self, state: RightsState, event: RightsEvent) -> None:
        self.from_state, self.event = state, event

    @property
    def is_final(self) -> bool:
        """Whether a right is gone; if not, a later question can still be answered."""
        return self.from_state in RIGHTS_TERMINALS

    def __str__(self) -> str:
        return f"{self.code}: state {self.from_state.value}, event {self.event.value}"


def rights_transition(state: RightsState, event: RightsEvent) -> RightsState:
    """The one function that decides a move; an ended state accepts no event."""
    try:
        return RIGHTS_EDGES[(state, event)]
    except KeyError:
        raise RightsWithdrawn(state, event) from None


def held_by(rights: Iterable[str], groups: Iterable[str]) -> frozenset[str]:
    """The roles and scopes of a person with the groups, which can open a server too."""
    return frozenset((*rights, *(f"group:{name}" for name in groups)))


class PresentRights:
    """Asks the engine again, after any wait, whether a person still holds their rights.

    The request that named the person has it. What the request does later, for example a
    step of a plan, a call that waited in a queue or a batch of a sync, asks here first.
    ``_fire`` is the only writer of ``state``.
    """

    def __init__(
        self, held: Iterable[str], read: Callable[[], Awaitable[Iterable[str]]]
    ) -> None:
        self._held = frozenset(held)
        self._read = read
        self._known_at = time.monotonic()
        self.state = RIGHTS_INITIAL

    def asked_by(
        self, read: Callable[[], Awaitable[Iterable[str]]], *, without: Iterable[str]
    ) -> PresentRights:
        """The same rights, except ``without``, asked by ``read`` from now on.

        For work that outlives its request: whatever that request presented may end first.
        """
        return PresentRights(self._held - frozenset(without), read)

    async def require(self) -> None:
        """Return when the rights are held, by the last read if it serves, else by a new one.

        Raises:
            RightsWithdrawn: a right of the request is gone, or nobody can say.
        """
        began = time.monotonic()
        if self._still_serves(began):
            return
        self._go_on(await self._asked())
        self._known_at = began

    def _still_serves(self, now: float) -> bool:
        """Whether the last read is enough; an ended right asks nobody any more."""
        if self.state in RIGHTS_TERMINALS:
            raise RightsWithdrawn(self.state, _RE.LOST)
        return self.state is _R.HELD and now - self._known_at <= RIGHT_AWAY_S

    def _go_on(self, event: RightsEvent) -> None:
        self._fire(event)
        if event is not _RE.CONFIRMED:
            raise RightsWithdrawn(self.state, event)

    def _fire(self, event: RightsEvent) -> None:
        self.state = rights_transition(self.state, event)

    async def _asked(self) -> RightsEvent:
        try:
            now = frozenset(await self._read())
        except PermissionError as refused:
            unread = getattr(refused, "code", "") == "IDENTITY_UNAVAILABLE"
            return _RE.UNANSWERED if unread else _RE.LOST
        except Exception:
            logger.warning("the rights of a person can not be read", exc_info=True)
            return _RE.UNANSWERED
        return _RE.LOST if self._held - now else _RE.CONFIRMED


async def require_present_rights(session: Any) -> None:
    """:meth:`PresentRights.require` for the person of ``session``, if it has one."""
    present = getattr(getattr(session, "actor", None), "present_rights", None)
    if present is not None:
        await present.require()
