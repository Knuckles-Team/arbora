"""The one line ``arbora-city up`` prints is a contract for scripts (ARBORA-DEPLOY-R019.22)."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.deployment import arbora_city
from arbora.identity.arbora_city_principal import ArboraCityPrincipalRefusal
from arbora.mcp_server import composition
from arbora.mcp_server.arbora_city_cli import CompositionEngine
from tests.deployment._arbora_city_support import healthy_probes

FIELDS = {
    "address": str,
    "serving": str,
    "webui": str,
    "city": str,
    "fleet": list,
    "health": dict,
    "environment": dict,
    "principals": list,
}


def _args(root: Path) -> argparse.Namespace:
    return argparse.Namespace(
        root=str(root),
        principal="operator",
        second_tenant_principal=None,
        port=19500,
        serving_port=19501,
        webui_port=19502,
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


@pytest.mark.spec("ARBORA-DEPLOY-R019.22")
def test_up_prints_one_complete_line_once_everything_serves(
    tmp_path: Path, engine: CompositionEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    printed_early: list[str] = []

    def run(command: Any, environment: Mapping[str, str]) -> int:
        printed_early.append(capsys.readouterr().out)
        return 0

    def fetch(url: str) -> tuple[int, str]:
        printed_early.append(capsys.readouterr().out)
        return 200, '<div id="root"></div>'

    arbora_city.up(
        _args(tmp_path),
        engine,
        hold=False,
        launcher=lambda *_: 7,
        probes=healthy_probes(run=run, fetch=fetch),
    )
    assert len(printed_early) == 3 and set(printed_early) == {""}
    out = capsys.readouterr().out
    assert out.endswith("\n") and out.count("\n") == 1
    line = json.loads(out)
    assert {name: type(line[name]) for name in FIELDS} == FIELDS
    assert line["serving"] == "127.0.0.1:19501"
    assert all(isinstance(name, str) for name in line["fleet"])
    assert set(line["health"]) >= {"mode", "fleet"}
    assert {"principal", "tenant", "role"} == set(line["principals"][0])


@pytest.mark.spec("ARBORA-DEPLOY-R019.22")
def test_a_start_that_fails_prints_no_line(
    tmp_path: Path, engine: CompositionEngine, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(ArboraCityPrincipalRefusal):
        arbora_city.up(
            _args(tmp_path),
            engine,
            hold=False,
            launcher=lambda *_: 7,
            probes=healthy_probes(fetch=lambda url: (503, "")),
        )
    assert capsys.readouterr().out == ""


@pytest.mark.spec("ARBORA-DEPLOY-R019.22")
def test_the_output_of_children_goes_to_standard_error() -> None:
    script = (
        "import os, sys\n"
        "from arbora.deployment import arbora_city as city\n"
        "say = [sys.executable, '-c', 'print(\"child\")']\n"
        "os.waitpid(city._launch(say, {}), 0)\n"
        "city._run_one_shot(say, {})\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", script], capture_output=True, text=True, check=True
    )
    assert done.stdout == "" and done.stderr.count("child") == 2
