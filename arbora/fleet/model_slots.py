"""The inference gateway slot of one model endpoint (ARBORA-CAPACITY-R752).

Every model request of a run takes a slot of its endpoint before it is sent. The
number of slots is the engine's answer for that endpoint, asked at each acquire through
:class:`~arbora.api.domain.fleet.throttle_service.ModelCapacityGate`: the smaller of the
engine's breaker-narrowed limit and the group slots it granted. Arbora holds no limit
of its own; with no decision the gate answers its fallback. An endpoint whose breaker is
open (an effective limit of zero) refuses ``CAPACITY_THROTTLED`` instead of queueing.
The slot also records each call's latency and outcome, the observations the next
engine question carries. The engine takes a place away for each slow answer. A model that
thinks or writes much is not overloaded, so an answer is slow only from the time on that
the operator named for this model (ARBORA-CAPACITY-R752.9).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator, Callable, Hashable, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager
from functools import partial
from typing import Any

from arbora.api.domain.fleet.throttle_service import (
    CAPACITY_THROTTLED,
    FALLBACK_MODEL_LIMIT,
    CapacityThrottled,
    ModelCapacity,
    ModelCapacityGate,
)
from arbora.core.model_registry import slow_after_seconds, wait_seconds
from arbora.core.run_end import RunEnd, RunEnded
from arbora.fleet.model_places import PlaceQueue, Pool, Ticket
from arbora.observability.gateway_metrics import MODEL_REQUESTS, MODEL_WAIT_SECONDS

__all__ = [
    "NoPlaceAtModel",
    "MAX_OBSERVATIONS",
    "model_limits",
    "places_of",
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
            'request (fallback). Add to its registry entry: "capacity": {"group": '
            '"<name>", "initial": N, "min": 1, "ceiling": N, "cell_ceiling": N, '
            '"group_slots": N}, with N requests at the same time',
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


def places_of(entry: Mapping[str, Any]) -> int:
    """The most requests that the operator allows at the same time for one endpoint."""
    if not _declares_capacity(entry):
        return FALLBACK_MODEL_LIMIT
    capacity = entry["capacity"]
    return min(int(capacity["ceiling"]), int(capacity["group_slots"]))


def _load_of(slots: ModelSlots | None, name: str) -> dict[str, int]:
    return {} if slots is None else slots.load(name)


def model_limits(
    entries: Mapping[str, Mapping[str, Any]], slots: ModelSlots | None
) -> list[dict[str, Any]]:
    """The limit each configured endpoint runs under and where that limit comes from."""
    rows: list[dict[str, Any]] = []
    for name in sorted(entries):
        last = None if slots is None else slots.last(name)
        limit, source, reason = _limit_row(entries[name], last)
        row = {"endpoint": name, "limit": limit, "source": source, "reason": reason}
        rows.append({**row, **_load_of(slots, name)})
    return rows


def _slow_ms(took_ms: int, slow_after_s: float | None) -> int:
    """The time of an answer that is slow for its model, else zero."""
    is_slow = slow_after_s is not None and took_ms > 1000 * slow_after_s
    return took_ms if is_slow else 0


class ModelObservations:
    """The latest call observations of each endpoint, newest last."""

    def __init__(self, clock_ms: Callable[[], int] | None = None) -> None:
        self.clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._rows: dict[str, deque[dict[str, Any]]] = defaultdict(
            lambda: deque(maxlen=MAX_OBSERVATIONS)
        )

    def record(
        self,
        endpoint: str,
        *,
        started_ms: int,
        ok: bool,
        slow_after_s: float | None = None,
    ) -> None:
        """Keep one answer; its time counts only when it is slow for this model."""
        now = self.clock_ms()
        self._rows[endpoint].append(
            {
                "at_ms": now,
                "latency_ms": _slow_ms(max(now - started_ms, 0), slow_after_s),
                "outcome": "success" if ok else "failure",
            }
        )

    @contextmanager
    def timed(self, endpoint: str, slow_after_s: float | None) -> Iterator[None]:
        """Keep the answer that the block waits for.

        A run that a person stops says nothing about the model, so nothing is kept.
        """
        keep = partial(
            self.record,
            endpoint,
            started_ms=self.clock_ms(),
            slow_after_s=slow_after_s,
        )
        try:
            yield
        except Exception:
            keep(ok=False)
            raise
        keep(ok=True)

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


class NoPlaceAtModel(RunEnded):
    """A request waited as long as the operator allows, and got no place."""

    def __init__(self, endpoint: str, waited_s: float) -> None:
        super().__init__(
            RunEnd.NO_PLACE_AT_MODEL,
            detail=f"no place at the model: {endpoint} had none for {waited_s:g} s "
            "(wait_seconds in the capacity section of its registry entry)",
        )


@contextmanager
def _counted(endpoint: str, state: str) -> Iterator[None]:
    gauge = MODEL_REQUESTS.labels(endpoint, state)
    gauge.inc()
    try:
        yield
    finally:
        gauge.dec()


def _throttled(endpoint: str, answer: ModelCapacity) -> CapacityThrottled:
    refusal = CapacityThrottled(CAPACITY_THROTTLED)
    refusal.details = {"endpoint": endpoint, "breaker": answer.breaker}
    return refusal


class ModelSlots:
    """At most the engine-decided number of model requests in flight per endpoint.

    The number is for the whole installation. Each of its ``processes`` takes its part.
    """

    def __init__(
        self,
        gate: ModelCapacityGate,
        observations: ModelObservations,
        *,
        entry_of: Callable[[str], Mapping[str, Any] | None] = lambda _endpoint: None,
        processes: int = 1,
    ) -> None:
        self._gate, self._observations = gate, observations
        self._entry_of, self._processes = entry_of, processes
        self._queue = PlaceQueue()
        self._last: dict[str, ModelCapacity] = {}

    def last(self, endpoint: str) -> ModelCapacity | None:
        """The answer the latest acquire of ``endpoint`` applied, or ``None``."""
        return self._last.get(endpoint)

    def part_of(self, places: int) -> int:
        """The part of ``places`` that this process may use; one at least."""
        return max(1, places // self._processes)

    def line_of(self, run: Hashable) -> Mapping[str, Any] | None:
        """Where ``run`` stands in the line for a model, or ``None`` when it does not wait."""
        return self._queue.line_of(run)

    def load(self, endpoint: str) -> dict[str, int]:
        """How many requests of this process are under way and how many wait."""
        waiting = len(self._queue.waiting(endpoint))
        return {"in_use": self._queue.in_use(endpoint), "waiting": waiting}

    async def _learn(self, endpoint: str) -> None:
        """Ask for the present limit; an open breaker refuses instead of a wait."""
        answer = await self._gate.limit_for(endpoint)
        self._last[endpoint] = answer
        places = min(answer.limit, answer.group_slots)
        if places < 1:
            raise _throttled(endpoint, answer)
        self._queue.set_pool(endpoint, self._pool(endpoint, places))

    def _pool(self, endpoint: str, places: int) -> Pool:
        capacity = (self._entry_of(endpoint) or {}).get("capacity") or {}
        shared = int(capacity.get("group_slots") or places)
        group = capacity.get("group") or ("alone", endpoint)
        return Pool(self.part_of(places), group, self.part_of(shared))

    def _wait_limit(self, endpoint: str) -> float:
        return wait_seconds(self._entry_of(endpoint))

    async def _take(self, ticket: Ticket) -> None:
        await self._learn(ticket.endpoint)
        while not ticket.given.is_set():
            self._queue.wait(ticket)
            if ticket.given.is_set():
                return
            await ticket.given.wait()
            # The limit can have become smaller while the request waited.
            await self._learn(ticket.endpoint)
            if self._queue.over(ticket):
                self._queue.leave(ticket)

    async def _place(self, ticket: Ticket) -> None:
        limit_s = self._wait_limit(ticket.endpoint)
        limit = asyncio.timeout(limit_s)
        try:
            async with limit:
                await self._take(ticket)
        except TimeoutError as exc:
            if not limit.expired():
                raise
            raise NoPlaceAtModel(ticket.endpoint, limit_s) from exc

    @asynccontextmanager
    async def slot(
        self, endpoint: str, run: Hashable = None, root: Hashable = None
    ) -> AsyncIterator[None]:
        """Hold one slot of ``endpoint`` for one model request of ``run`` below ``root``."""
        ticket = self._queue.ticket(endpoint, run, root)
        try:
            with _counted(endpoint, "waiting"):
                await self._place(ticket)
            MODEL_WAIT_SECONDS.labels(endpoint).observe(time.monotonic() - ticket.since)
            with _counted(endpoint, "under_way"):
                slow = slow_after_seconds(self._entry_of(endpoint))
                with self._observations.timed(endpoint, slow):
                    yield
        finally:
            self._queue.leave(ticket)
