"""Teardown leaves no process, port or store (ARBORA-DEPLOY-R019.10)."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from arbora.deployment import sandbox
from arbora.deployment.sandbox_run import RUN_FILE, SandboxRun, SandboxState
from arbora.identity.sandbox_principal import SandboxPrincipalRefusal


class Engine:
    def __init__(self) -> None:
        self.stood_down: list[str] = []

    def ensure(self, port: int, persist_dir: Path, extra_args: Any) -> Any:
        class Endpoint:
            address = f"127.0.0.1:{port}"

        return Endpoint()

    def stand_down(self, address: str) -> None:
        self.stood_down.append(address)


def _args(root: Path) -> argparse.Namespace:
    return argparse.Namespace(
        root=str(root),
        principal="operator",
        second_tenant_principal=None,
        port=19300,
        serving_port=19301,
        webui_port=19302,
    )


@pytest.fixture(autouse=True)
def _pinned(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sandbox, "resolve_engine", lambda *a, **k: "pinned")


@pytest.mark.spec("ARBORA-DEPLOY-R019.10")
def test_down_stops_in_reverse_order_and_leaves_no_process_port_or_store(
    tmp_path: Path,
) -> None:
    engine = Engine()
    pids = iter([111, 222])
    sandbox.up(
        _args(tmp_path),
        engine,
        hold=False,
        launcher=lambda *_: next(pids),
    )
    record = json.loads((tmp_path / sandbox.STATE_FILE).read_text())
    store = Path(record["store"])
    assert store.is_dir() and (tmp_path / RUN_FILE).is_file()
    assert SandboxRun.resume(tmp_path).state is SandboxState.RUNNING

    # A second process, as a later start step (web UI, fixture connector) would add.
    sandbox._record(tmp_path / sandbox.STATE_FILE, processes=[111, 222, 333])
    stopped: list[int] = []
    assert sandbox.down(
        _args(tmp_path),
        engine,
        terminate=stopped.append,
        alive=lambda pid: False,
        listening=lambda port: False,
    )
    assert stopped == [333, 222, 111]
    assert engine.stood_down == [record["address"]]
    assert not store.exists()
    assert not (tmp_path / sandbox.STATE_FILE).exists()
    assert not (tmp_path / RUN_FILE).exists()
    # A second down reports that nothing runs and applies no event.
    assert sandbox.down(_args(tmp_path), engine) is False
    assert not (tmp_path / RUN_FILE).exists()


@pytest.mark.spec("ARBORA-DEPLOY-R019.10")
def test_a_remaining_process_or_port_refuses_naming_each_and_fails_the_run(
    tmp_path: Path,
) -> None:
    engine = Engine()
    sandbox.up(_args(tmp_path), engine, hold=False, launcher=lambda *_: 4242)
    with pytest.raises(SandboxPrincipalRefusal) as refused:
        sandbox.down(
            _args(tmp_path),
            engine,
            terminate=lambda pid: None,
            alive=lambda pid: pid == 4242,
            listening=lambda port: port == 19302,
        )
    assert refused.value.code == "SANDBOX_TEARDOWN_INCOMPLETE"
    assert "process 4242" in str(refused.value) and "port 19302" in str(refused.value)
    assert SandboxRun.resume(tmp_path).state is SandboxState.FAILED


@pytest.mark.spec("ARBORA-DEPLOY-R019.10")
def test_a_failed_run_also_stops_and_cleans_a_real_process(tmp_path: Path) -> None:
    engine = Engine()

    class Failing(Engine):
        def ensure(self, *a: Any, **k: Any) -> Any:
            raise RuntimeError("engine did not start")

    with pytest.raises(RuntimeError):
        sandbox.up(_args(tmp_path), Failing(), hold=False, launcher=lambda *_: 1)
    assert SandboxRun.resume(tmp_path).state is SandboxState.FAILED
    leftover = json.loads((tmp_path / sandbox.STATE_FILE).read_text())
    assert Path(leftover["store"]).is_dir()

    real = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    sandbox._record(tmp_path / sandbox.STATE_FILE, processes=[real.pid])
    try:
        assert sandbox.down(_args(tmp_path), engine)
        deadline = time.monotonic() + 10
        while real.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert real.poll() is not None
    finally:
        if real.poll() is None:
            real.kill()
    assert not Path(leftover["store"]).exists()
    assert not (tmp_path / RUN_FILE).exists()
