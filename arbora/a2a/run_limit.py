"""How many new agent runs one caller may start per day (ARBORA-A2A-R001.2.2.3).

The engine keeps the delegation of every admitted run, so an endless sender would fill its
store. The count lives in this process: a restart starts it anew, and each replica counts
for itself.
"""

from __future__ import annotations

import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

from arbora.api.domain.gateway.rate_limit import TokenBucket
from arbora.core.a2a_errors import A2ARunLimitReached
from arbora.core.settings import RuntimeConfig
from arbora.security.actor_context import ActorType

__all__ = ["RunLimit"]

_DAY_S = 86_400.0
#: Callers that one process remembers; the one that was quiet the longest goes first.
_MAX_CALLERS = 10_000


class RunLimit:
    """A day's runs per caller at once, refilled evenly over the day."""

    def __init__(
        self,
        *,
        per_person: int,
        per_service: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._per_day = {True: per_person, False: per_service}
        self._clock = clock
        self._buckets: OrderedDict[tuple[str, str], TokenBucket] = OrderedDict()
        self._lock = threading.Lock()

    @classmethod
    def of(cls, config: RuntimeConfig) -> RunLimit:
        """The limit that the deployment sets."""
        return cls(
            per_person=config.a2a_runs_per_person_per_day,
            per_service=config.a2a_runs_per_service_per_day,
        )

    def admit(self, session: Any, principal: str, *, step: Any = None) -> None:
        """Count one new run of ``principal``, or refuse it with the time to wait.

        A ``step`` of a graph belongs to the run that the person started and counted.
        """
        if step is None:
            self._count(session, principal)

    def _count(self, session: Any, principal: str) -> None:
        limit = self._per_day[session.actor.actor_type is ActorType.HUMAN]
        now = self._clock()
        key = (str(session.tenant), principal)
        with self._lock:
            bucket = self._buckets.pop(key, None) or TokenBucket(
                limit / _DAY_S, float(limit), now
            )
            self._buckets[key] = bucket
            allowed, wait_s = bucket.consume(now)
            while len(self._buckets) > _MAX_CALLERS:
                self._buckets.popitem(last=False)
        if not allowed:
            raise A2ARunLimitReached(limit, math.ceil(wait_s))
