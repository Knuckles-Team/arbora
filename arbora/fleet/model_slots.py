"""The inference gateway slot of one model endpoint (ARBORA-CAPACITY-R752).

Every model request of a run takes a slot of its endpoint before it is sent. The
number of slots is the engine's answer for that endpoint, asked at each acquire through
:class:`~arbora.api.domain.fleet.throttle_service.ModelCapacityGate`: the smaller of the
engine's breaker-narrowed limit and the group slots it granted. Arbora holds no limit
of its own; with no decision the gate answers its fallback. An endpoint whose breaker is
open (an effective limit of zero) refuses ``CAPACITY_THROTTLED`` instead of queueing.
The slot also records each call's latency and outcome, the observations the next
engine question carries.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from typing import Any

from arbora.api.domain.fleet.throttle_service import (
    CAPACITY_THROTTLED,
    FALLBACK_MODEL_LIMIT,
    CapacityThrottled,
    ModelCapacity,
    ModelCapacityGate,
)

__all__ = [
    "MAX_OBSERVATIONS",
    "model_limits",
    "warn_undeclared_endpoints",
    "ModelObservations",
    "ModelSlots",
    "declared_bounds",
]

#: The engine's bound on the observations one ``model_capacity`` question carries.
MAX_OBSERVATIONS = 1_000
_BOUND_FIELDS = ("group", "initial", "min", "ceiling", "cell_ceiling", "group_slots")


logger = logging.getLogger(__name__)


def _declares_capacity(entry: Mapping[str, Any]) -> bool:
    try:
        declared_bounds(entry, now_ms=0)
    except LookupError:
        return False
    return True


def warn_undeclared_endpoints(entries: Mapping[str, Mapping[str, Any]]) -> list[str]:
    """Warn once per configured endpoint that declares no capacity; return their ids.

    Such an endpoint runs one request at a time (the fallback limit) until its registry
    entry carries a ``capacity`` section.
    """
    undeclared = [
        name for name, entry in entries.items() if not _declares_capacity(entry)
    ]
    for name in undeclared:
        logger.warning(
            "model endpoint %s declares no capacity bounds: limited to 1 concurrent "
            "request (fallback); add a capacity section to its registry entry",
            name,
        )
    return undeclared


def _limit_row(
    entry: Mapping[str, Any], last: ModelCapacity | None
) -> tuple[int | None, str, str | None]:
    """``(limit, source, reason)`` of one endpoint from its entry and its last answer."""
    if not _declares_capacity(entry):
        return FALLBACK_MODEL_LIMIT, "fallback", "no capacity declared"
    if last is None:
        return None, "unasked", None
    reason = "no engine decision" if last.source == "fallback" else None
    return min(last.limit, last.group_slots), last.source, reason


def model_limits(
    entries: Mapping[str, Mapping[str, Any]], slots: ModelSlots | None
) -> list[dict[str, Any]]:
    """The limit each configured endpoint runs under and where that limit comes from."""
    rows: list[dict[str, Any]] = []
    for name in sorted(entries):
        last = None if slots is None else slots.last(name)
        limit, source, reason = _limit_row(entries[name], last)
        rows.append(
            {"endpoint": name, "limit": limit, "source": source, "reason": reason}
        )
    return rows


class ModelObservations:
    """The latest call observations of each endpoint, newest last."""

    def __init__(self, clock_ms: Callable[[], int] | None = None) -> None:
        self.clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._rows: dict[str, deque[dict[str, Any]]] = defaultdict(
            lambda: deque(maxlen=MAX_OBSERVATIONS)
        )

    def record(self, endpoint: str, *, started_ms: int, ok: bool) -> None:
        now = self.clock_ms()
        self._rows[endpoint].append(
            {
                "at_ms": now,
                "latency_ms": max(now - started_ms, 0),
                "outcome": "success" if ok else "failure",
            }
        )

    def recorded(self, endpoint: str) -> list[dict[str, Any]]:
        return list(self._rows[endpoint])


def declared_bounds(entry: Mapping[str, Any] | None, *, now_ms: int) -> dict[str, Any]:
    """The declared bounds of a registry endpoint's ``capacity`` section, plus ``now_ms``.

    Raises ``LookupError`` when the endpoint declares none: the gate then answers its
    fallback, since the engine cannot decide inside bounds nobody declared.
    """
    declared = (entry or {}).get("capacity")
    if not isinstance(declared, Mapping) or set(_BOUND_FIELDS) - set(declared):
        raise LookupError("the endpoint declares no capacity bounds")
    return {**{name: declared[name] for name in _BOUND_FIELDS}, "now_ms": now_ms}


class ModelSlots:
    """At most the engine-decided number of model requests in flight per endpoint."""

    def __init__(
        self, gate: ModelCapacityGate, observations: ModelObservations
    ) -> None:
        self._gate, self._observations = gate, observations
        self._in_flight: dict[str, int] = defaultdict(int)
        self._released: dict[str, asyncio.Condition] = {}
        self._last: dict[str, ModelCapacity] = {}

    def last(self, endpoint: str) -> ModelCapacity | None:
        """The answer the latest acquire of ``endpoint`` applied, or ``None``."""
        return self._last.get(endpoint)

    def _condition(self, endpoint: str) -> asyncio.Condition:
        return self._released.setdefault(endpoint, asyncio.Condition())

    @asynccontextmanager
    async def slot(self, endpoint: str) -> AsyncIterator[None]:
        """Hold one slot of ``endpoint`` for the length of one model request."""
        condition = self._condition(endpoint)
        while True:
            answer = await self._gate.limit_for(endpoint)
            self._last[endpoint] = answer
            allowed = min(answer.limit, answer.group_slots)
            async with condition:
                if allowed < 1:
                    refusal = CapacityThrottled(CAPACITY_THROTTLED)
                    refusal.details = {"endpoint": endpoint, "breaker": answer.breaker}
                    raise refusal
                if self._in_flight[endpoint] < allowed:
                    self._in_flight[endpoint] += 1
                    break
                await condition.wait()
        started = self._observations.clock_ms()
        ok = False
        try:
            yield
            ok = True
        finally:
            self._observations.record(endpoint, started_ms=started, ok=ok)
            async with condition:
                self._in_flight[endpoint] -= 1
                condition.notify_all()
