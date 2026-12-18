"""A use-case run is one explicit machine; a phase waits for the approvals before it (ARBORA-FLEET-R100.1)."""

from __future__ import annotations

import itertools
from dataclasses import replace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.usecase.runs import (
    EDGES,
    USECASE_RUN_TRANSITION_ILLEGAL,
    UsecaseRunEvent,
    UsecaseRunState,
    UsecaseRunTransitionIllegal,
    admit_phase,
    advance,
    open_run,
    transition,
)

pytestmark = pytest.mark.spec("ARBORA-FLEET-R100.1")

S, E = UsecaseRunState, UsecaseRunEvent
_COMPILED: dict[str, Any] = {
    "case": "c1",
    "phases": [{"approvals": []}, {"approvals": [{"step": "send"}]}, {"approvals": []}],
}


@pytest.mark.parametrize(
    ("state", "event", "target"),
    [pytest.param(s, e, t, id=f"{s.value}-{e.value}") for (s, e), t in EDGES.items()],
)
def test_legal_edge(
    state: UsecaseRunState, event: UsecaseRunEvent, target: UsecaseRunState
) -> None:
    assert transition(state, event, last_phase=True, acts_done=True) is target


def test_every_illegal_pair_is_refused() -> None:
    for state, event in itertools.product(S, E):
        if (state, event) in EDGES:
            continue
        with pytest.raises(UsecaseRunTransitionIllegal) as refused:
            transition(state, event, last_phase=True, acts_done=True)
        assert refused.value.code == USECASE_RUN_TRANSITION_ILLEGAL
        assert refused.value.details["from_state"] == state.value
        assert refused.value.details["event"] == event.value


def test_the_guards_hold_the_answer_and_the_grant() -> None:
    with pytest.raises(UsecaseRunTransitionIllegal):
        transition(S.RUNNING, E.ANSWER, last_phase=False)
    with pytest.raises(UsecaseRunTransitionIllegal):
        transition(S.AWAITING_APPROVAL, E.APPROVAL_GRANTED, acts_done=False)


def test_a_later_phase_is_refused_until_the_acts_of_the_earlier_one_are_done() -> None:
    record = open_run("tenant:one", "run-1", _COMPILED)
    admit_phase(record, 0)
    with pytest.raises(OperationRefused) as ahead:
        admit_phase(record, 2)
    assert ahead.value.code == "USECASE_PHASE_OUT_OF_ORDER"
    record = advance(record, E.START)
    record = advance(record, E.APPROVAL_FILED)
    assert record.state is S.AWAITING_APPROVAL
    # The act step of phase 1 is open: a grant is refused, and so is phase 2.
    with pytest.raises(UsecaseRunTransitionIllegal):
        advance(replace(record, phase=1), E.APPROVAL_GRANTED)
    waiting = replace(record, state=S.RUNNING, phase=2)
    with pytest.raises(OperationRefused) as open_:
        admit_phase(waiting, 2)
    assert open_.value.code == "USECASE_APPROVAL_OPEN"
    approved = replace(waiting, acts={0: {}, 1: {"send": "plan:1"}, 2: {}})
    admit_phase(approved, 2)


def test_a_denied_or_expired_approval_refuses_the_run() -> None:
    for event in (E.APPROVAL_DENIED, E.APPROVAL_EXPIRED):
        record = advance(
            advance(open_run("t", "r", _COMPILED), E.START), E.APPROVAL_FILED
        )
        refused = advance(record, event)
        assert refused.state is S.REFUSED
        with pytest.raises(OperationRefused) as stopped:
            admit_phase(refused, 0)
        assert stopped.value.code == "USECASE_APPROVAL_DENIED"
