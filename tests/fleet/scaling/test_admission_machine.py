"""An admission is one machine that never holds more than the endpoint limit (ARBORA-CAPACITY-R750.757)."""

from __future__ import annotations

import itertools
from collections.abc import Sequence

import pytest

from arbora.fleet.scaling.admission import (
    CAPACITY_LIMIT_REACHED,
    CAPACITY_TRANSITION_ILLEGAL,
    EDGES,
    HOLDING,
    AdmissionRecord,
    CapacityAdmissions,
    CapacityEvent,
    CapacityLimitReached,
    CapacityState,
    CapacityTransitionIllegal,
    admission_transition,
    used,
)

pytestmark = pytest.mark.spec("ARBORA-CAPACITY-R750.757")

S, E = CapacityState, CapacityEvent


def _record(
    state: CapacityState, *, klass: str = "chat", requested: int = 1
) -> AdmissionRecord:
    return AdmissionRecord("a1", "ep", klass, requested, requested, state)


@pytest.mark.parametrize(
    ("state", "event", "target"),
    [pytest.param(s, e, t, id=f"{s.value}-{e.value}") for (s, e), t in EDGES.items()],
)
def test_legal_edge(
    state: CapacityState, event: CapacityEvent, target: CapacityState
) -> None:
    moved = admission_transition(
        _record(state), event, used_now=0, limit=4, reserved_chat=1
    )
    assert moved.state is target
    assert moved.version == 1


def test_every_illegal_pair_is_refused() -> None:
    for state, event in itertools.product(S, E):
        if (state, event) in EDGES:
            continue
        record = _record(state)
        with pytest.raises(CapacityTransitionIllegal) as refused:
            admission_transition(record, event, used_now=0, limit=4)
        assert refused.value.code == CAPACITY_TRANSITION_ILLEGAL
        assert refused.value.details["machine"] == "CapacityAdmission"
        assert refused.value.details["from_state"] == state.value
        assert refused.value.details["event"] == event.value


class MemoryStore:
    """Records by id, with the compare-and-set of the real store."""

    def __init__(self) -> None:
        self.records: dict[str, AdmissionRecord] = {}

    async def get(self, admission_id: str) -> AdmissionRecord | None:
        return self.records.get(admission_id)

    async def holding(self, endpoint: str) -> Sequence[AdmissionRecord]:
        return [
            r
            for r in self.records.values()
            if r.endpoint == endpoint and r.state in HOLDING
        ]

    async def put(self, record: AdmissionRecord, expected_version: int) -> bool:
        stored = self.records.get(record.admission_id)
        if (stored.version if stored else -1) != expected_version:
            return False
        self.records[record.admission_id] = record
        return True


async def test_a_stale_admit_cannot_overfill_the_endpoint() -> None:
    store = MemoryStore()
    admissions = CapacityAdmissions(store)
    for name in ("one", "two"):
        await admissions.request(name, "ep", "chat", 2)
    await admissions.apply("one", E.ADMIT, limit=3)
    # The engine answered "admit" for the second before it saw the first.
    with pytest.raises(CapacityLimitReached) as full:
        await admissions.apply("two", E.ADMIT, limit=3)
    assert full.value.code == CAPACITY_LIMIT_REACHED
    assert (await store.get("two")) == AdmissionRecord("two", "ep", "chat", 2)
    assert used(await store.holding("ep")) == 2


async def test_a_background_start_never_spends_the_reserved_chat_share() -> None:
    admissions = CapacityAdmissions(MemoryStore())
    await admissions.request("bg", "ep", "research", 3)
    with pytest.raises(CapacityLimitReached):
        await admissions.apply("bg", E.ADMIT, limit=4, reserved_chat=2)
    await admissions.request("chat", "ep", "chat", 4)
    assert (
        await admissions.apply("chat", E.ADMIT, limit=4, reserved_chat=2)
    ).granted == 4


async def test_release_returns_exactly_what_was_granted_once() -> None:
    store = MemoryStore()
    admissions = CapacityAdmissions(store)
    await admissions.request("a", "ep", "chat", 2)
    await admissions.apply("a", E.ADMIT, limit=4)
    await admissions.apply("a", E.START, limit=4)
    assert used(await store.holding("ep")) == 2
    assert await admissions.release("a", limit=4) == 2
    assert used(await store.holding("ep")) == 0
    assert await admissions.release("a", limit=4) == 0
    stored = await store.get("a")
    assert stored is not None and stored.state is S.RELEASED


async def test_two_writers_on_one_record_are_ordered_by_the_version() -> None:
    store = MemoryStore()
    record = await CapacityAdmissions(store).request("a", "ep", "chat", 1)
    moved = admission_transition(record, E.ADMIT, used_now=0, limit=2)
    assert await store.put(moved, record.version)
    # A second writer still holding the old version loses.
    assert not await store.put(
        admission_transition(record, E.QUEUE, used_now=0, limit=2), record.version
    )
    assert store.records["a"].state is S.ADMITTED
