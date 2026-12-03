"""ARBORA-FLEET-R094.5: the eval run is an explicit state machine in the harness."""

from __future__ import annotations

import pytest

from arbora.evals.run_machine import (
    RUN_EDGES,
    IllegalRunTransition,
    RunEvent,
    RunState,
    transition,
)


@pytest.mark.spec("ARBORA-FLEET-R094.5")
@pytest.mark.parametrize(("state", "event"), sorted(RUN_EDGES, key=str))
def test_every_legal_edge_and_each_illegal_edge_is_refused(
    state: RunState, event: RunEvent
) -> None:
    assert transition(state, event) is RUN_EDGES[(state, event)]


@pytest.mark.spec("ARBORA-FLEET-R094.5")
def test_illegal_pairs_raise_the_typed_refusal_and_terminals_stay() -> None:
    assert len(RUN_EDGES) == 4
    illegal = [
        (state, event)
        for state in RunState
        for event in RunEvent
        if (state, event) not in RUN_EDGES
    ]
    assert len(illegal) == len(RunState) * len(RunEvent) - 4
    for state, event in illegal:
        with pytest.raises(IllegalRunTransition) as raised:
            transition(state, event)
        assert raised.value.code == "ILLEGAL_TRANSITION"
        assert raised.value.from_state is state and raised.value.event is event
    for terminal in (RunState.SCORED, RunState.FAILED):
        assert not any(state is terminal for state, _ in RUN_EDGES)
