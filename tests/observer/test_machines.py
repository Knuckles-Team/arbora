"""Explicit observer machines refuse every illegal pair (ARBORA-OPS-R960.4, R960.8)."""

from __future__ import annotations

import itertools
from typing import Any

import pytest

from arbora.observer.machines import (
    GateEvent,
    GateState,
    ReleaseGateMachine,
    RemediationEvent,
    RemediationMachine,
    RemediationState,
    TransitionRefused,
)


def _exhaust(machine_type: Any, states: Any, events: Any, legal: Any) -> None:
    for state, event in itertools.product(states, events):
        machine = machine_type(state)
        if (state, event) in legal:
            assert machine.apply(event) is legal[(state, event)]
            assert machine.state is legal[(state, event)]
        else:
            with pytest.raises(TransitionRefused) as refused:
                machine.apply(event)
            assert refused.value.code == "TRANSITION_REFUSED"
            assert machine.state is state  # a refused event moves nothing


@pytest.mark.spec("ARBORA-OPS-R960.4")
def test_release_gate_every_edge_and_every_illegal_pair() -> None:
    s, e = GateState, GateEvent
    legal = {
        (s.PENDING, e.START): s.RUNNING,
        (s.RUNNING, e.GATE_PASSED): s.PASSED,
        (s.RUNNING, e.FAIL): s.FAILED,
        (s.PENDING, e.WAIVE): s.WAIVED,
        (s.RUNNING, e.WAIVE): s.WAIVED,
    }
    _exhaust(ReleaseGateMachine, list(s), list(e), legal)
    assert ReleaseGateMachine().state is s.PENDING


@pytest.mark.spec("ARBORA-OPS-R960.8")
def test_remediation_every_edge_and_every_illegal_pair() -> None:
    s, e = RemediationState, RemediationEvent
    legal = {
        (s.PROPOSED, e.APPROVE): s.APPROVED,
        (s.PROPOSED, e.REJECT): s.REJECTED,
        (s.APPROVED, e.APPLY): s.APPLIED,
        (s.APPROVED, e.FAIL): s.FAILED,
    }
    _exhaust(RemediationMachine, list(s), list(e), legal)
    assert RemediationMachine().state is s.PROPOSED
