"""One read of a person for the decisions of one request (ARBORA-IDENTITY-R009.8).

The read gives the state of the account, from when on tokens count, and the rights
together. It begins after the token of the request was verified. It belongs to this request,
person, tenant and token: it is taken once, and nothing else can find it. A decision after
any wait reads again.
"""

from __future__ import annotations

import time
from collections.abc import Mapping, MutableMapping
from dataclasses import dataclass
from typing import Any

from .token_age import Cutoff

__all__ = ["PersonReading", "keep_for_request", "take_for_request"]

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
