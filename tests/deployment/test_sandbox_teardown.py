"""Teardown leaves no process, port or store (ARBORA-DEPLOY-R019.10)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from arbora.deployment import sandbox
from arbora.deployment.sandbox_run import RUN_STATE_FILE, SandboxRun, SandboxState
from arbora.identity.sandbox_principal import SandboxPrincipalRefusal
from arbora.mcp_server import composition
from arbora.mcp_server.sandbox_cli import CompositionEngine
from tests.deployment._sandbox_support import healthy_probes

NOTHING_REMAINS = (lambda pid: False, lambda port: False)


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
    monkeypatch.setattr(sandbox, "resolve_engine", lambda *a, **k: "pinned")
    monkeypatch.setattr(
        composition,
        "ensure_local_engine",
        lambda config, attachments: SimpleNamespace(address=f"127.0.0.1:{config.port}"),
    )
    monkeypatch.setattr(composition, "stand_down_engine", lambda *a: None)
    return CompositionEngine()


def _up(root: Path, engine: CompositionEngine, pids: list[int]) -> None:
    started = iter(pids)
    sandbox.up(
        _args(root),
        engine,
        hold=False,
        launcher=lambda *_: next(started),
        probes=healthy_probes(),
    )


@pytest.mark.spec("ARBORA-DEPLOY-R019.10")
def test_down_stops_last_started_first_and_leaves_no_process_port_or_store(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    root = tmp_path / "sandbox"
    _up(root, engine, list(range(1001, 1040)))
    record = json.loads((root / sandbox.STATE_FILE).read_text())
    store = Path(record["store"])
    assert store.is_dir() and (root / RUN_STATE_FILE).is_file()
    assert {19300, 19301, 19302} <= set(record["ports"])
    stopped: list[int] = []
    assert sandbox.down(
        _args(root), engine, terminate=stopped.append, proof=NOTHING_REMAINS
    )
    assert stopped == list(reversed(record["processes"]))
    assert not store.exists()
    assert not (root / sandbox.STATE_FILE).exists()
    assert not (root / RUN_STATE_FILE).exists()
    # A second down reports that nothing runs and applies no event.
    assert sandbox.down(_args(root), engine) is False
    assert not (root / RUN_STATE_FILE).exists()


@pytest.mark.spec("ARBORA-DEPLOY-R019.10")
def test_a_remaining_process_or_port_refuses_naming_each_and_fails_the_run(
    tmp_path: Path, engine: CompositionEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sandbox, "TEARDOWN_WAIT_S", 0.0)
    root = tmp_path / "sandbox"
    _up(root, engine, [4242] * 39)
    with pytest.raises(SandboxPrincipalRefusal) as refused:
        sandbox.down(
            _args(root),
            engine,
            terminate=lambda pid: None,
            proof=(lambda pid: pid == 4242, lambda port: port == 19302),
        )
    assert refused.value.code == "SANDBOX_TEARDOWN_INCOMPLETE"
    assert "process 4242" in str(refused.value) and "port 19302" in str(refused.value)
    assert SandboxRun.resume(root).state is SandboxState.FAILED


@pytest.mark.spec("ARBORA-DEPLOY-R019.10")
def test_a_failed_run_also_stops_and_cleans(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    root = tmp_path / "sandbox"

    def broken(command: object, environment: object) -> int:
        raise OSError("cannot start")

    with pytest.raises(OSError, match="cannot start"):
        sandbox.up(
            _args(root), engine, hold=False, launcher=broken, probes=healthy_probes()
        )
    assert SandboxRun.resume(root).state is SandboxState.FAILED
    leftover = json.loads((root / sandbox.STATE_FILE).read_text())
    assert Path(leftover["store"]).is_dir()
    assert sandbox.down(
        _args(root), engine, terminate=lambda pid: None, proof=NOTHING_REMAINS
    )
    assert not Path(leftover["store"]).exists()
    assert not (root / RUN_STATE_FILE).exists()
