"""The SandboxRun state machine: the edge table is the only authority (R019.6)."""

from __future__ import annotations

import itertools

import pytest

from arbora.deployment.sandbox_run import (
    SANDBOX_RUN_EDGES,
    SandboxEvent,
    SandboxState,
    SandboxTransitionRefused,
    transition,
)
from arbora.work_items import TransitionRefused

_S, _E = SandboxState, SandboxEvent
LEGAL = {
    "idle-start": (_S.IDLE, _E.START, _S.STARTING),
    "starting-ready": (_S.STARTING, _E.READY, _S.RUNNING),
    "starting-fail": (_S.STARTING, _E.FAIL, _S.FAILED),
    "running-drive": (_S.RUNNING, _E.DRIVE, _S.DRIVING),
    "driving-drive_done": (_S.DRIVING, _E.DRIVE_DONE, _S.RUNNING),
    "running-fail": (_S.RUNNING, _E.FAIL, _S.FAILED),
    "driving-fail": (_S.DRIVING, _E.FAIL, _S.FAILED),
    "running-stop": (_S.RUNNING, _E.STOP, _S.STOPPING),
    "driving-stop": (_S.DRIVING, _E.STOP, _S.STOPPING),
    "failed-stop": (_S.FAILED, _E.STOP, _S.STOPPING),
    "stopping-stopped": (_S.STOPPING, _E.STOPPED, _S.IDLE),
    "stopping-fail": (_S.STOPPING, _E.FAIL, _S.FAILED),
}
ILLEGAL = [
    pytest.param(state, event, id=f"{state.value}-{event.value}")
    for state, event in itertools.product(_S, _E)
    if (state, event) not in SANDBOX_RUN_EDGES
]


@pytest.mark.spec("ARBORA-DEPLOY-R019.6")
@pytest.mark.parametrize(("state", "event", "target"), LEGAL.values(), ids=LEGAL)
def test_each_legal_edge_moves_state(
    state: SandboxState, event: SandboxEvent, target: SandboxState
) -> None:
    assert transition(state, event) is target
    assert len(SANDBOX_RUN_EDGES) == len(LEGAL)


@pytest.mark.spec("ARBORA-DEPLOY-R019.6")
@pytest.mark.parametrize(("state", "event"), ILLEGAL)
def test_every_illegal_pair_is_refused_with_the_typed_error(
    state: SandboxState, event: SandboxEvent
) -> None:
    with pytest.raises(SandboxTransitionRefused) as refused:
        transition(state, event)
    error = refused.value
    assert isinstance(error, TransitionRefused)
    assert error.code == "SANDBOX_TRANSITION_REFUSED"
    assert (error.machine, error.from_state, error.event) == (
        "SandboxRun",
        state.value,
        event.value,
    )
