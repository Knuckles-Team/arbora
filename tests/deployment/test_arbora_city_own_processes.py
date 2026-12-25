"""``up`` trusts its own processes, not a port that answers (ARBORA-DEPLOY-R019.24)."""

from __future__ import annotations

import argparse
import socket
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from arbora.deployment import arbora_city
from arbora.identity.arbora_city_principal import ArboraCityPrincipalRefusal
from arbora.mcp_server import composition
from arbora.mcp_server.arbora_city_cli import CompositionEngine
from tests.deployment._arbora_city_support import healthy_probes


def _args(root: Path) -> argparse.Namespace:
    return argparse.Namespace(
        root=str(root),
        principal="operator",
        second_tenant_principal=None,
        port=19600,
        serving_port=19601,
        webui_port=19602,
    )


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> CompositionEngine:
    monkeypatch.setattr(arbora_city, "resolve_engine", lambda *a, **k: "pinned")
    monkeypatch.setattr(
        composition,
        "ensure_local_engine",
        lambda config, attachments: SimpleNamespace(address=f"127.0.0.1:{config.port}"),
    )
    return CompositionEngine()


@pytest.mark.spec("ARBORA-DEPLOY-R019.24")
def test_a_serving_process_that_ended_refuses_though_its_port_answers(
    tmp_path: Path, engine: CompositionEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    ended = subprocess.Popen([sys.executable, "-c", ""])
    ended.wait()
    onboarded: list[object] = []
    pids = iter([1] * 35 + [ended.pid])
    probes = healthy_probes(
        alive=lambda pid: pid == 1 or arbora_city._alive(pid),
        run=lambda command, environment: onboarded.append(command) or 0,
    )
    with pytest.raises(ArboraCityPrincipalRefusal) as refused:
        arbora_city.up(
            _args(tmp_path),
            engine,
            hold=False,
            launcher=lambda *_: next(pids),
            probes=probes,
        )
    assert refused.value.code == "ARBORA_CITY_PROCESS_ENDED"
    assert "arbora" in str(refused.value) and "fixture" not in str(refused.value)
    # Nothing was sent to the stranger behind the port.
    assert onboarded == [] and capsys.readouterr().out == ""


@pytest.mark.spec("ARBORA-DEPLOY-R019.24")
def test_a_connector_that_ends_during_the_start_refuses_and_is_named(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    pids = iter(range(100, 136))
    gone: set[int] = set()

    def run(command: object, environment: object) -> int:
        gone.add(100)
        return 0

    with pytest.raises(ArboraCityPrincipalRefusal, match="fixture-") as refused:
        arbora_city.up(
            _args(tmp_path),
            engine,
            hold=False,
            launcher=lambda *_: next(pids),
            probes=healthy_probes(alive=lambda pid: pid not in gone, run=run),
        )
    assert refused.value.code == "ARBORA_CITY_PROCESS_ENDED"


@pytest.mark.spec("ARBORA-DEPLOY-R019.24")
def test_free_ports_are_different_and_no_outgoing_connection_gets_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ports = arbora_city._free_ports(60)
    assert len(set(ports)) == 60
    first = arbora_city._first_outgoing_port()
    assert all(arbora_city.LOWEST_PORT <= port < first for port in ports)

    # Every port of the range is taken: the search ends and refuses.
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        port = taken.getsockname()[1]
        monkeypatch.setattr(arbora_city, "LOWEST_PORT", port)
        monkeypatch.setattr(arbora_city, "_first_outgoing_port", lambda: port + 1)
        with pytest.raises(ArboraCityPrincipalRefusal, match="no free loopback port"):
            arbora_city._free_ports(1)
