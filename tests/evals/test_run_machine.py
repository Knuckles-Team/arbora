"""The eval run is an explicit state machine (ARBORA-FLEET-R094.5)."""

from __future__ import annotations

import itertools

import pytest

from arbora.evals.run_machine import (
    RUN_EDGES,
    RUN_INITIAL,
    RUN_TERMINALS,
    IllegalRunTransition,
    RunEvent,
    RunState,
    transition,
)


@pytest.mark.spec("ARBORA-FLEET-R094.5")
def test_every_legal_edge_and_each_illegal_edge_is_refused() -> None:
    assert RUN_INITIAL is RunState.QUEUED
    assert RUN_TERMINALS == {RunState.SCORED, RunState.FAILED}
    assert len(RUN_EDGES) == 4
    for edge in RUN_EDGES:
        assert transition(edge.source, edge.event) is edge.target
    legal = {(e.source, e.event) for e in RUN_EDGES}
    for state, event in itertools.product(RunState, RunEvent):
        if (state, event) in legal:
            continue
        with pytest.raises(IllegalRunTransition) as raised:
            transition(state, event)
        assert raised.value.code == "ILLEGAL_TRANSITION"
        assert (raised.value.from_state, raised.value.event) == (state, event)
    for terminal in RUN_TERMINALS:
        assert not any(e.source is terminal for e in RUN_EDGES)
