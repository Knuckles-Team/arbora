"""``SandboxRun`` is an explicit state machine (ARBORA-DEPLOY-R019.6)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from arbora.deployment.sandbox_run import (
    EDGES,
    RUN_FILE,
    SandboxEvent,
    SandboxRun,
    SandboxState,
    SandboxTransitionRefused,
)

S, E = SandboxState, SandboxEvent

# The twelve edges the row names, written out independently of the table under test.
LEGAL = [
    pytest.param(S.IDLE, E.START, S.STARTING, id="idle-start"),
    pytest.param(S.STARTING, E.READY, S.RUNNING, id="starting-ready"),
    pytest.param(S.STARTING, E.FAIL, S.FAILED, id="starting-fail"),
    pytest.param(S.RUNNING, E.DRIVE, S.DRIVING, id="running-drive"),
    pytest.param(S.DRIVING, E.DRIVE_DONE, S.RUNNING, id="driving-drive_done"),
    pytest.param(S.RUNNING, E.FAIL, S.FAILED, id="running-fail"),
    pytest.param(S.DRIVING, E.FAIL, S.FAILED, id="driving-fail"),
    pytest.param(S.RUNNING, E.STOP, S.STOPPING, id="running-stop"),
    pytest.param(S.DRIVING, E.STOP, S.STOPPING, id="driving-stop"),
    pytest.param(S.FAILED, E.STOP, S.STOPPING, id="failed-stop"),
    pytest.param(S.STOPPING, E.STOPPED, S.IDLE, id="stopping-stopped"),
    pytest.param(S.STOPPING, E.FAIL, S.FAILED, id="stopping-fail"),
]


@pytest.mark.spec("ARBORA-DEPLOY-R019.6")
@pytest.mark.parametrize(("state", "event", "target"), LEGAL)
def test_each_legal_edge_moves_state(
    tmp_path: Path, state: SandboxState, event: SandboxEvent, target: SandboxState
) -> None:
    run = SandboxRun(tmp_path, state)
    assert run.apply(event) is target
    assert json.loads((tmp_path / RUN_FILE).read_text())["state"] == target.value
    assert SandboxRun.resume(tmp_path).state is target


@pytest.mark.spec("ARBORA-DEPLOY-R019.6")
def test_every_illegal_pair_is_refused_with_the_typed_error(tmp_path: Path) -> None:
    assert len(S) == 6 and len(E) == 7 and len(EDGES) == 12
    refused = 0
    for state in S:
        for event in E:
            if (state, event) in EDGES:
                continue
            run = SandboxRun(tmp_path, state)
            with pytest.raises(SandboxTransitionRefused) as raised:
                run.apply(event)
            assert raised.value.code == "SANDBOX_TRANSITION_REFUSED"
            assert raised.value.machine == "SandboxRun"
            assert (raised.value.from_state, raised.value.event) == (state, event)
            assert run.state is state
            assert not (tmp_path / RUN_FILE).exists()
            refused += 1
    assert refused == 6 * 7 - 12
