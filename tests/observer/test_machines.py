"""Every edge and every illegal pair of the observer machines (ARBORA-OPS-R960.4, R960.8)."""

from __future__ import annotations

import itertools

import pytest

from arbora.observer import emit as observer
from arbora.observer.machines import (
    RELEASE_GATE_EDGES,
    REMEDIATION_EDGES,
    GateEvent,
    GateState,
    ReleaseGateMachine,
    RemediationEvent,
    RemediationMachine,
    RemediationState,
    TransitionRefused,
)


@pytest.fixture(autouse=True)
def _fresh_queue() -> None:
    observer._queue = None
    observer._dropped.clear()


def _drain() -> list[observer.ObserverEvent]:
    queue = observer.events()
    return [queue.get_nowait() for _ in range(queue.qsize())]


@pytest.mark.spec("ARBORA-OPS-R960.4")
def test_release_gate_every_edge_and_every_illegal_pair() -> None:
    assert len(RELEASE_GATE_EDGES) == 5
    for state, event in itertools.product(GateState, GateEvent):
        machine = ReleaseGateMachine("acceptance", "mcp-a", "urn:arbora:connector:a")
        machine.state = state
        _drain()
        if (state, event) in RELEASE_GATE_EDGES:
            assert machine.apply(event) == RELEASE_GATE_EDGES[(state, event)]
            [emitted] = _drain()
            assert emitted.kind is observer.ObserverKind.RELEASE_GATE
            assert emitted.state == machine.state.value.lower()
            assert dict(emitted.attrs) == {"gate": "acceptance", "target": "mcp-a"}
        else:
            with pytest.raises(TransitionRefused) as refused:
                machine.apply(event)
            assert refused.value.code == "TRANSITION_REFUSED"
            assert machine.state is state and _drain() == []


@pytest.mark.spec("ARBORA-OPS-R960.8")
def test_remediation_every_edge_and_every_illegal_pair() -> None:
    assert len(REMEDIATION_EDGES) == 4
    for state, event in itertools.product(RemediationState, RemediationEvent):
        machine = RemediationMachine("urn:arbora:run:r1", state)
        _drain()
        if (state, event) in REMEDIATION_EDGES:
            assert machine.apply(event) == REMEDIATION_EDGES[(state, event)]
            [emitted] = _drain()
            assert emitted.kind is observer.ObserverKind.REMEDIATION
            assert emitted.state == machine.state.value.lower()
            assert emitted.subject == "urn:arbora:run:r1"
        else:
            with pytest.raises(TransitionRefused):
                machine.apply(event)
            assert machine.state is state and _drain() == []
    proposed = RemediationMachine("urn:arbora:run:r2")
    proposed.start()
    assert [e.state for e in _drain()] == ["proposed"]
