"""Teardown leaves no process, port or store (R019.10)."""

from __future__ import annotations

import argparse
import socket
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.deployment import sandbox
from arbora.deployment.sandbox_fleet import ConnectorLaunch, SandboxFleetProfile
from arbora.identity.sandbox_principal import SandboxPrincipalRefusal
from arbora.mcp_server import composition
from arbora.mcp_server.sandbox_cli import CompositionEngine

#: A real process that holds a loopback port open until it is stopped.
_LISTENER = (
    "import socket, sys, time\n"
    "s = socket.socket()\n"
    "s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)\n"
    "s.bind(('127.0.0.1', int(sys.argv[1])))\n"
    "s.listen()\n"
    "time.sleep(600)\n"
)
PROFILE = SandboxFleetProfile(
    connectors=frozenset({"alpha"}),
    launches=(ConnectorLaunch("alpha", "alpha-pkg", "alpha-mcp"),),
    name="test",
)


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _listening(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def _real_listener(started: list[tuple[int, int]]) -> sandbox.Launcher:
    """Start a real listening process on the port each command names."""

    def launch(item: sandbox.Launch) -> int:
        command = list(item.command)
        port = int(command[command.index("--port") + 1])
        pid = sandbox._launch(
            sandbox.Launch(
                [sys.executable, "-c", _LISTENER, str(port)],
                item.environment,
                log=item.log,
            )
        )
        deadline = time.monotonic() + 10
        while not _listening(port) and time.monotonic() < deadline:
            time.sleep(0.05)
        started.append((pid, port))
        return pid

    return launch


@pytest.fixture
def args(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> argparse.Namespace:
    monkeypatch.setattr(
        composition,
        "ensure_local_engine",
        lambda config, _a: SimpleNamespace(address=f"127.0.0.1:{config.port}"),
    )
    monkeypatch.setattr(composition, "stand_down_engine", lambda *_: None)
    monkeypatch.setattr(sandbox, "resolve_engine", lambda *a, **k: "pinned")
    monkeypatch.setattr(sandbox, "load_sandbox_profile", lambda name: PROFILE)
    return argparse.Namespace(
        root=str(tmp_path / "root"),
        principal="operator",
        second_tenant_principal=None,
        engine_port=_free_port(),
        port=_free_port(),
        webui_port=_free_port(),
        store=None,
        fleet="test",
    )


def _up(args: argparse.Namespace, started: list[tuple[int, int]]) -> dict[str, Any]:
    return sandbox.up(
        args,
        CompositionEngine(),
        hold=False,
        launcher=_real_listener(started),
        prober=lambda urls, timeout: dict.fromkeys(urls, 1),
    )


@pytest.mark.spec("ARBORA-DEPLOY-R019.10")
def test_down_leaves_no_process_port_or_store(args: argparse.Namespace) -> None:
    started: list[tuple[int, int]] = []
    summary = _up(args, started)
    assert len(started) == 2  # the connector, then the serving process
    assert all(sandbox._alive(pid) and _listening(port) for pid, port in started)

    assert sandbox.down(args, CompositionEngine()) is True

    assert not any(sandbox._alive(pid) for pid, _ in started)
    assert not any(_listening(port) for _, port in started)
    assert not Path(summary["store"]).exists()
    assert not (Path(args.root) / sandbox.STATE_FILE).exists()
    # A second down reports that nothing runs.
    assert sandbox.down(args, CompositionEngine()) is False


@pytest.mark.spec("ARBORA-DEPLOY-R019.10")
def test_a_survivor_is_named_in_the_refusal(args: argparse.Namespace) -> None:
    started: list[tuple[int, int]] = []
    _up(args, started)

    with pytest.raises(SandboxPrincipalRefusal) as refused:
        sandbox.down(args, CompositionEngine(), terminate=lambda pid: None)
    assert refused.value.code == "SANDBOX_TEARDOWN_INCOMPLETE"
    for pid, port in started:
        assert f"process {pid}" in str(refused.value)
        assert f"port {port}" in str(refused.value)
    # The run is failed, and a failed run still stops and cleans.
    state = (Path(args.root) / sandbox.STATE_FILE).read_text()
    assert '"state": "failed"' in state
    assert sandbox.down(args, CompositionEngine()) is True
    assert not any(sandbox._alive(pid) for pid, _ in started)
