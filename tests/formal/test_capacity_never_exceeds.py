"""capacity/never_exceeds holds on the admission machine as it is written (ARBORA-CAPACITY-R750.757).

Every sequence of events, up to a bound, over a small endpoint with a chat
reserve: the held count is at most the limit, background starts never spend the
reserved chat share, a released record holds none, and no record leaves a
terminal state. The walk applies the real ``admission_transition``.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from arbora.fleet.scaling.admission import (
    TERMINALS,
    AdmissionRecord,
    CapacityEvent,
    CapacityLimitReached,
    CapacityState,
    CapacityTransitionIllegal,
    admission_transition,
    used,
)

pytestmark = pytest.mark.spec("ARBORA-CAPACITY-R750.757")

_LIMIT, _RESERVED, _DEPTH = 3, 1, 5
_START = (
    AdmissionRecord("c", "ep", "chat", 2),
    AdmissionRecord("b", "ep", "research", 1),
    AdmissionRecord("d", "ep", "research", 2),
)


def _step(
    records: tuple[AdmissionRecord, ...], index: int, event: CapacityEvent
) -> tuple[AdmissionRecord, ...] | None:
    held = used([r for i, r in enumerate(records) if i != index])
    try:
        moved = admission_transition(
            records[index], event, used_now=held, limit=_LIMIT, reserved_chat=_RESERVED
        )
    except (CapacityTransitionIllegal, CapacityLimitReached):
        return None
    return (*records[:index], moved, *records[index + 1 :])


def test_the_theorem_checks_against_the_current_model() -> None:
    seen: set[tuple[AdmissionRecord, ...]] = {_START}
    frontier: list[tuple[AdmissionRecord, ...]] = [_START]
    for _ in range(_DEPTH):
        grown = []
        for records in frontier:
            for index, event in (
                (i, e) for i in range(len(records)) for e in CapacityEvent
            ):
                after = _step(records, index, event)
                if after is None:
                    continue
                assert records[index].state not in TERMINALS
                _check(after)
                key = tuple(replace(r, version=0) for r in after)
                if key not in seen:
                    seen.add(key)
                    grown.append(after)
        frontier = grown
    assert len(seen) > 20


def _check(records: tuple[AdmissionRecord, ...]) -> None:
    assert used(records) <= _LIMIT
    background = used([r for r in records if r.klass != "chat"])
    assert background <= _LIMIT - _RESERVED
    for record in records:
        if record.state is CapacityState.RELEASED:
            assert used([record]) == 0
