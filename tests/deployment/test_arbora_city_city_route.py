"""arbora-city serves the live city route on the arbora-city Arbora (ARBORA-DEPLOY-R019.7)."""

from __future__ import annotations

import argparse
import os
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace

import pytest

from arbora.deployment import arbora_city
from arbora.identity.arbora_city_principal import ArboraCityPrincipalRefusal
from arbora.mcp_server import composition
from arbora.mcp_server.arbora_city_cli import CompositionEngine
from tests.deployment._arbora_city_support import healthy_probes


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


def _args(root: Path) -> argparse.Namespace:
    return argparse.Namespace(
        root=str(root),
        principal="operator",
        second_tenant_principal=None,
        port=19500,
        serving_port=19501,
        webui_port=19502,
    )


@pytest.mark.spec("ARBORA-DEPLOY-R019.7")
def test_the_city_route_is_fetched_after_arbora_is_ready_and_its_address_printed(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    fetched: list[str] = []

    def fetch(url: str) -> tuple[int | None, str]:
        fetched.append(url)
        return 200, '<!doctype html><div id="root"></div>'

    summary = arbora_city.up(
        _args(tmp_path / "arbora-city"),
        engine,
        hold=False,
        launcher=lambda command, environment: 1,
        probes=healthy_probes(fetch=fetch),
    )
    assert fetched == ["http://127.0.0.1:19502/apps/city"]
    assert summary["city"] == "http://127.0.0.1:19502/apps/city"
    # The one web UI is the co-service on its loopback port; no other web UI and no demo flag.
    assert summary["environment"]["ARBORA_WEBUI_PORT"] == "19502"
    assert not any("VITE_" in name or "MOCK" in name for name in summary["environment"])


@pytest.mark.spec("ARBORA-DEPLOY-R019.7")
@pytest.mark.parametrize(
    ("answer", "named"),
    [
        pytest.param((503, ""), "503", id="status-503"),
        pytest.param((404, "<html>"), "404", id="status-404"),
        pytest.param((200, "<html>not the shell</html>"), "200", id="no-page-shell"),
        pytest.param((None, ""), "no status", id="no-answer"),
    ],
)
def test_a_city_route_that_is_not_served_refuses_naming_the_status(
    tmp_path: Path,
    engine: CompositionEngine,
    answer: tuple[int | None, str],
    named: str,
) -> None:
    with pytest.raises(ArboraCityPrincipalRefusal) as refused:
        arbora_city.up(
            _args(tmp_path / "arbora-city"),
            engine,
            hold=False,
            launcher=lambda command, environment: 1,
            probes=healthy_probes(fetch=lambda url: answer),
        )
    assert refused.value.code == "ARBORA_CITY_ROUTE_UNAVAILABLE"
    assert named in str(refused.value) and "/apps/city" in str(refused.value)


@pytest.mark.spec("ARBORA-DEPLOY-R019.7")
def test_the_demo_flag_never_reaches_a_process_the_arbora_city_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("VITE_CITY_ARBORA_CITY", "1")
    seen: dict[str, str] = {}

    class _Popen:
        pid = 4242

        def __init__(self, command: Sequence[str], **kwargs: Mapping[str, str]) -> None:
            seen.update(kwargs["env"])

    monkeypatch.setattr(arbora_city.subprocess, "Popen", _Popen)
    assert arbora_city._launch(["true"], {"ARBORA_AUTH_MODE": "none"}) == 4242
    assert "VITE_CITY_ARBORA_CITY" not in seen
    assert seen["ARBORA_AUTH_MODE"] == "none" and "PATH" in seen
    assert (
        os.environ["VITE_CITY_ARBORA_CITY"] == "1"
    )  # the caller's own environment is untouched
