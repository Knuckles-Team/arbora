"""``ArboraCityRun`` is an explicit state machine with a typed refusal per illegal edge (ARBORA-DEPLOY-R019.6)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from arbora.deployment import arbora_city, arbora_city_run
from arbora.deployment.arbora_city_run import ArboraCityEvent as E
from arbora.deployment.arbora_city_run import ArboraCityRun, ArboraCityTransitionRefused
from arbora.deployment.arbora_city_run import ArboraCityState as S
from arbora.identity.arbora_city_principal import ArboraCityPrincipalRefusal
from arbora.mcp_server import composition
from arbora.mcp_server.arbora_city_cli import CompositionEngine
from arbora.work_items import TransitionRefused
from tests.architecture.single_writer import field_writers
from tests.deployment._arbora_city_support import NOTHING_REMAINS, healthy_probes

# The edges the row names, written out independently of the table under test.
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
LEGAL_PAIRS = {(p.values[0], p.values[1]) for p in LEGAL}
ILLEGAL = [
    pytest.param(state, event, id=f"{state.value.lower()}-{event.value}")
    for state in S
    for event in E
    if (state, event) not in LEGAL_PAIRS
]


@pytest.mark.spec("ARBORA-DEPLOY-R019.6")
@pytest.mark.parametrize(("state", "event", "target"), LEGAL)
def test_each_legal_edge_moves_state(
    tmp_path: Path, state: S, event: E, target: S
) -> None:
    run = ArboraCityRun(tmp_path, state)
    assert run.apply(event) is target
    assert run.state is target
    stored = json.loads((tmp_path / arbora_city_run.RUN_STATE_FILE).read_text())
    assert stored == {"state": target.value}
    assert ArboraCityRun.resume(tmp_path).state is target
    assert arbora_city_run.transition(state, event) is target


@pytest.mark.spec("ARBORA-DEPLOY-R019.6")
def test_the_table_is_exactly_the_named_edges() -> None:
    assert dict(arbora_city_run.EDGES) == {
        (a, e): t for a, e, t in (p.values for p in LEGAL)
    }
    assert [s.value for s in S] == [
        "Idle", "Starting", "Running", "Driving", "Stopping", "Failed",
    ]  # fmt: skip
    assert [e.value for e in E] == [
        "start", "ready", "drive", "drive_done", "stop", "stopped", "fail",
    ]  # fmt: skip
    assert len(ILLEGAL) == len(S) * len(E) - 12 == 30


@pytest.mark.spec("ARBORA-DEPLOY-R019.6")
@pytest.mark.parametrize(("state", "event"), ILLEGAL)
def test_every_illegal_pair_is_refused_with_the_typed_error(
    tmp_path: Path, state: S, event: E
) -> None:
    run = ArboraCityRun(tmp_path, state)
    with pytest.raises(
        ArboraCityTransitionRefused, match="ARBORA_CITY_TRANSITION_REFUSED"
    ) as raised:
        run.apply(event)
    refusal = raised.value
    assert refusal.code == "ARBORA_CITY_TRANSITION_REFUSED"
    assert (refusal.machine, refusal.from_state, refusal.event) == (
        "ArboraCityRun",
        state.value,
        event.value,
    )
    assert isinstance(refusal, TransitionRefused)
    assert run.state is state
    assert not (tmp_path / arbora_city_run.RUN_STATE_FILE).exists()


@pytest.mark.spec("ARBORA-DEPLOY-R019.6")
def test_a_missing_run_state_is_idle_and_only_apply_writes_the_state() -> None:
    assert ArboraCityRun.resume(Path("/nonexistent-arbora-city-root")).state is S.IDLE
    writers = {
        pair
        for pair in field_writers("arbora/deployment", {"state"})
        if pair[0].endswith("deployment/arbora_city_run.py")
    }
    assert {name for _, name in writers} <= {"apply", "__init__"}


def _args(root: Path) -> argparse.Namespace:
    return argparse.Namespace(
        root=str(root),
        principal="operator",
        second_tenant_principal=None,
        port=19300,
        serving_port=19301,
        webui_port=19302,
    )


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> CompositionEngine:
    monkeypatch.setattr(arbora_city, "resolve_engine", lambda *a, **k: "pinned")
    monkeypatch.setattr(
        composition,
        "ensure_local_engine",
        lambda config, attachments: SimpleNamespace(address=f"127.0.0.1:{config.port}"),
    )
    monkeypatch.setattr(composition, "stand_down_engine", lambda *a: None)
    return CompositionEngine()


def _state(root: Path) -> S:
    return ArboraCityRun.resume(root).state


@pytest.mark.spec("ARBORA-DEPLOY-R019.6")
def test_up_and_down_walk_idle_starting_running_stopping_idle(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    root = tmp_path / "arbora-city"
    seen: list[S] = []

    def launcher(command: object, environment: object) -> int:
        seen.append(_state(root))  # the work of `start` runs while Starting
        return 11

    arbora_city.up(
        _args(root), engine, hold=False, launcher=launcher, probes=healthy_probes()
    )
    assert set(seen) == {S.STARTING}
    assert _state(root) is S.RUNNING
    assert (
        arbora_city.down(
            _args(root), engine, terminate=lambda pid: None, proof=NOTHING_REMAINS
        )
        is True
    )
    assert _state(root) is S.IDLE


@pytest.mark.spec("ARBORA-DEPLOY-R019.6")
def test_a_failed_start_applies_fail_and_down_recovers_it(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    root = tmp_path / "arbora-city"
    stopped: list[int] = []

    def broken(command: object, environment: object) -> int:
        raise OSError("cannot launch")

    with pytest.raises(OSError, match="cannot launch"):
        arbora_city.up(
            _args(root), engine, hold=False, launcher=broken, probes=healthy_probes()
        )
    assert _state(root) is S.FAILED
    # A failed run is not started again in place: the edge is refused, typed.
    with pytest.raises(ArboraCityPrincipalRefusal):
        arbora_city.up(
            _args(root),
            engine,
            hold=False,
            launcher=lambda *_: 1,
            probes=healthy_probes(),
        )
    assert (
        arbora_city.down(
            _args(root), engine, terminate=stopped.append, proof=NOTHING_REMAINS
        )
        is True
    )
    assert _state(root) is S.IDLE
    assert not (root / arbora_city.STATE_FILE).exists()


@pytest.mark.spec("ARBORA-DEPLOY-R019.6")
def test_down_on_an_idle_run_prints_that_nothing_runs_and_applies_no_event(
    tmp_path: Path, engine: CompositionEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    root = tmp_path / "arbora-city"
    assert arbora_city.down(_args(root), engine) is False
    assert "nothing runs" in capsys.readouterr().out
    assert not (root / arbora_city_run.RUN_STATE_FILE).exists()


@pytest.mark.spec("ARBORA-DEPLOY-R019.6")
def test_a_failed_teardown_applies_fail_from_stopping(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    root = tmp_path / "arbora-city"
    arbora_city.up(
        _args(root),
        engine,
        hold=False,
        launcher=lambda *_: 5,
        probes=healthy_probes(),
    )

    def refuse(pid: int) -> None:
        raise OSError("cannot stop")

    with pytest.raises(OSError, match="cannot stop"):
        arbora_city.down(_args(root), engine, terminate=refuse)
    assert _state(root) is S.FAILED
    assert (
        arbora_city.down(
            _args(root),
            engine,
            terminate=lambda pid: None,
            proof=(lambda pid: False, lambda port: False),
        )
        is True
    )
    assert _state(root) is S.IDLE
