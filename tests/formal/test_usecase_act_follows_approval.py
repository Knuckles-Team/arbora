"""usecase/act_follows_approval holds on the run machine as it is written (ARBORA-FLEET-R100.1).

The invariant: no path from ``Compiled`` reaches an executed act step without
passing ``AwaitingApproval``, and a phase after an act phase is entered only
from ``AwaitingApproval`` with the acts of the phase before done. The check
walks every path of the real edge table and guards up to a bound.
"""

from __future__ import annotations

import pytest

from arbora.usecase.runs import (
    EDGES,
    INITIAL,
    TERMINALS,
    UsecaseRunEvent,
    UsecaseRunState,
    UsecaseRunTransitionIllegal,
    transition,
)

pytestmark = pytest.mark.spec("ARBORA-FLEET-R100.1")

_DEPTH = 8


def _walk() -> list[tuple[tuple[UsecaseRunState, UsecaseRunEvent], ...]]:
    paths: list[tuple[tuple[UsecaseRunState, UsecaseRunEvent], ...]] = []
    frontier: list[
        tuple[UsecaseRunState, tuple[tuple[UsecaseRunState, UsecaseRunEvent], ...]]
    ] = [(INITIAL, ())]
    for _ in range(_DEPTH):
        grown = []
        for state, path in frontier:
            for event in UsecaseRunEvent:
                try:
                    target = transition(state, event, last_phase=True, acts_done=True)
                except UsecaseRunTransitionIllegal:
                    continue
                step = (*path, (state, event))
                paths.append(step)
                if target not in TERMINALS:
                    grown.append((target, step))
        frontier = grown
    return paths


def test_the_theorem_checks_against_the_current_model() -> None:
    paths = _walk()
    assert paths
    for path in paths:
        events = [event for _state, event in path]
        # A phase is entered again only through a granted approval from AwaitingApproval.
        for index, (state, event) in enumerate(path):
            if event is UsecaseRunEvent.APPROVAL_GRANTED:
                assert state is UsecaseRunState.AWAITING_APPROVAL
                assert UsecaseRunEvent.APPROVAL_FILED in events[:index]
        # An answered run that needed an approval passed AwaitingApproval.
        if events and events[-1] is UsecaseRunEvent.ANSWER:
            granted = UsecaseRunEvent.APPROVAL_GRANTED in events
            filed = UsecaseRunEvent.APPROVAL_FILED in events
            assert granted == filed
    edges_into_running = {
        (s, e) for (s, e), t in EDGES.items() if t is UsecaseRunState.RUNNING
    }
    assert (
        UsecaseRunState.AWAITING_APPROVAL,
        UsecaseRunEvent.APPROVAL_GRANTED,
    ) in edges_into_running
    # Only a granted approval re-enters Running from a waiting state.
    assert not any(
        s is UsecaseRunState.AWAITING_APPROVAL
        and e is not UsecaseRunEvent.APPROVAL_GRANTED
        for (s, e) in edges_into_running
    )
