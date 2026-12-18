"""An agent start is one machine that never holds more than the endpoint limit (ARBORA-CAPACITY-R750.757).

The engine answers admit, queue or refuse (R750.756); the host applies the
answer through :func:`admission_transition`, which checks the limit again at the
edge so a stale answer cannot overfill the endpoint. ``used`` is read from the
stored records, never from a counter held beside them. The record is written by
compare-and-set on its ``version``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Protocol

from arbora.api.invoke.pipeline import OperationRefused

__all__ = [
    "CAPACITY_LIMIT_REACHED",
    "CAPACITY_TRANSITION_ILLEGAL",
    "EDGES",
    "HOLDING",
    "INITIAL",
    "TERMINALS",
    "AdmissionRecord",
    "AdmissionStore",
    "CapacityAdmissions",
    "CapacityEvent",
    "CapacityLimitReached",
    "CapacityState",
    "CapacityTransitionIllegal",
    "admission_transition",
    "used",
]

MACHINE = "CapacityAdmission"
CAPACITY_TRANSITION_ILLEGAL = "CAPACITY_TRANSITION_ILLEGAL"
CAPACITY_LIMIT_REACHED = "CAPACITY_LIMIT_REACHED"
CHAT = "chat"


class CapacityState(StrEnum):
    """Where one agent start is; ``Released`` and ``Refused`` end it."""

    REQUESTED = "Requested"
    ADMITTED = "Admitted"
    QUEUED = "Queued"
    RUNNING = "Running"
    RELEASED = "Released"
    REFUSED = "Refused"


class CapacityEvent(StrEnum):
    """What happens to an agent start."""

    ADMIT = "admit"
    QUEUE = "queue"
    REFUSE = "refuse"
    PROMOTE = "promote"
    EXPIRE = "expire"
    START = "start"
    RELEASE = "release"


_S, _E = CapacityState, CapacityEvent
INITIAL = _S.REQUESTED
TERMINALS = frozenset({_S.RELEASED, _S.REFUSED})
#: The states whose ``granted`` count is held against the endpoint.
HOLDING = frozenset({_S.ADMITTED, _S.RUNNING})
#: ``admit`` and ``promote`` are guarded by the limit and the reserved chat share.
EDGES: Mapping[tuple[CapacityState, CapacityEvent], CapacityState] = MappingProxyType(
    {
        (_S.REQUESTED, _E.ADMIT): _S.ADMITTED,
        (_S.REQUESTED, _E.QUEUE): _S.QUEUED,
        (_S.REQUESTED, _E.REFUSE): _S.REFUSED,
        (_S.QUEUED, _E.PROMOTE): _S.ADMITTED,
        (_S.QUEUED, _E.EXPIRE): _S.REFUSED,
        (_S.ADMITTED, _E.START): _S.RUNNING,
        (_S.ADMITTED, _E.RELEASE): _S.RELEASED,
        (_S.RUNNING, _E.RELEASE): _S.RELEASED,
    }
)
_GUARDED = frozenset({_E.ADMIT, _E.PROMOTE})


@dataclass(frozen=True, slots=True)
class AdmissionRecord:
    """The data of one agent start; ``granted`` is what it holds while it holds any."""

    admission_id: str
    endpoint: str
    klass: str
    requested: int
    granted: int = 0
    state: CapacityState = INITIAL
    version: int = 0


class CapacityTransitionIllegal(OperationRefused):
    """An event the admission state does not accept; the record is unchanged."""

    def __init__(self, state: CapacityState, event: CapacityEvent) -> None:
        super().__init__(
            CAPACITY_TRANSITION_ILLEGAL,
            {
                "machine": MACHINE,
                "from_state": state.value,
                "event": event.value,
                "reason": "illegal edge",
            },
        )


class CapacityLimitReached(OperationRefused):
    """The guard of ``admit`` or ``promote`` failed: the endpoint would be overfilled."""

    def __init__(self, record: AdmissionRecord, used_now: int, limit: int) -> None:
        super().__init__(
            CAPACITY_LIMIT_REACHED,
            {
                "endpoint": record.endpoint,
                "class": record.klass,
                "requested": record.requested,
                "used": used_now,
                "limit": limit,
            },
        )


def used(records: Sequence[AdmissionRecord]) -> int:
    """The count held against an endpoint: ``granted`` over its holding records."""
    return sum(r.granted for r in records if r.state in HOLDING)


def _fits(
    record: AdmissionRecord, used_now: int, limit: int, reserved_chat: int
) -> bool:
    """``used + requested <= limit``; a background class also leaves the chat share."""
    ceiling = limit if record.klass == CHAT else limit - reserved_chat
    return used_now + record.requested <= ceiling


def admission_transition(
    record: AdmissionRecord,
    event: CapacityEvent,
    *,
    used_now: int,
    limit: int,
    reserved_chat: int = 0,
) -> AdmissionRecord:
    """The one function that decides every edge of an admission, guards included."""
    target = EDGES.get((record.state, event))
    if target is None:
        raise CapacityTransitionIllegal(record.state, event)
    granted = record.granted
    if event in _GUARDED:
        if not _fits(record, used_now, limit, reserved_chat):
            raise CapacityLimitReached(record, used_now, limit)
        granted = record.requested
    return replace(record, state=target, granted=granted, version=record.version + 1)


class AdmissionStore(Protocol):
    """Admission records by id; ``put`` is a compare-and-set on ``version``."""

    async def get(self, admission_id: str) -> AdmissionRecord | None: ...

    async def holding(self, endpoint: str) -> Sequence[AdmissionRecord]:
        """The endpoint's records in ``Admitted`` or ``Running``."""
        ...

    async def put(self, record: AdmissionRecord, expected_version: int) -> bool:
        """Write ``record`` if the stored one is at ``expected_version`` (-1 = absent)."""
        ...


class CapacityAdmissions:
    """Applies the engine's admit, queue and refuse answers through the machine."""

    def __init__(self, store: AdmissionStore) -> None:
        self._store = store

    async def request(
        self, admission_id: str, endpoint: str, klass: str, requested: int
    ) -> AdmissionRecord:
        record = AdmissionRecord(admission_id, endpoint, klass, requested)
        if not await self._store.put(record, -1):
            raise CapacityTransitionIllegal(INITIAL, _E.ADMIT)
        return record

    async def apply(
        self,
        admission_id: str,
        event: CapacityEvent,
        *,
        limit: int,
        reserved_chat: int = 0,
    ) -> AdmissionRecord:
        """Fire ``event``; a stale write is retried against the stored record."""
        for _attempt in range(3):
            record = await self._store.get(admission_id)
            if record is None:
                raise OperationRefused("NOT_FOUND", {"admission_id": admission_id})
            held = await self._store.holding(record.endpoint)
            moved = admission_transition(
                record,
                event,
                used_now=used(held),
                limit=limit,
                reserved_chat=reserved_chat,
            )
            if await self._store.put(moved, record.version):
                return moved
        raise OperationRefused("CONFLICT", {"admission_id": admission_id})

    async def release(
        self, admission_id: str, *, limit: int, reserved_chat: int = 0
    ) -> int:
        """Release once: the count returned is exactly what was granted, then nothing."""
        record = await self._store.get(admission_id)
        if record is None or record.state in TERMINALS:
            return 0
        await self.apply(
            admission_id, _E.RELEASE, limit=limit, reserved_chat=reserved_chat
        )
        return record.granted
