"""arbora-city onboards the fixture fleet and proves it covers the city (ARBORA-DEPLOY-R019.8)."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal

import pytest

from arbora.deployment import arbora_city
from arbora.deployment.arbora_city_fleet import load_arbora_city_profile
from arbora.identity.arbora_city_principal import ArboraCityPrincipalRefusal
from arbora.mcp_server import composition
from arbora.mcp_server.arbora_city_cli import CompositionEngine
from tests.deployment._arbora_city_support import (
    NOTHING_REMAINS,
    city_manifest,
    healthy_probes,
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


def _args(root: Path) -> argparse.Namespace:
    return argparse.Namespace(
        root=str(root),
        principal="operator",
        second_tenant_principal=None,
        port=19400,
        serving_port=19401,
        webui_port=19402,
    )


class _Recorder:
    def __init__(self) -> None:
        self.launched: list[list[str]] = []

    def __call__(self, command: Sequence[str], environment: Mapping[str, str]) -> int:
        self.launched.append(list(command))
        return 1000 + len(self.launched)


def _all_but_the_bank(environment: Mapping[str, str]) -> frozenset[str]:
    return healthy_probes().in_fixture_mode(environment) - {"fixture-bank"}


def _ports_of_the_fixtures(fleet: Sequence[Sequence[str]], profile: Any) -> list[str]:
    """The port of each fixture command, which serves its own profile on its own port."""
    ports = [command[-1] for command in fleet]
    assert len(set(ports)) == len(ports) and min(map(int, ports)) >= 1024
    assert [list(command) for command in fleet] == [
        [
            sys.executable, "-P", "-m", "scion_sdk.fixtures.fleet",
            "serve", entry.profile, "--port", port,
        ]
        for entry, port in zip(profile.entries, ports, strict=True)
    ]  # fmt: skip
    return ports


@pytest.mark.spec("ARBORA-DEPLOY-R019.8")
def test_up_onboards_every_profile_in_fixture_mode_and_covers_the_manifest_with_seams(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    manifest = city_manifest()
    profile = load_arbora_city_profile(manifest=manifest)
    root = tmp_path / "arbora-city"
    launcher = _Recorder()
    ran: list[list[str]] = []

    def record_run(command: Sequence[str], env: Mapping[str, str]) -> int:
        ran.append(list(command))
        return 0

    probes = healthy_probes(run=record_run)

    summary = arbora_city.up(
        _args(root), engine, hold=False, launcher=launcher, probes=probes
    )

    # One fixture connector per profile, each on its own loopback port, then the serving process.
    fleet, serving = launcher.launched[:-1], launcher.launched[-1]
    assert len(fleet) == len(profile.entries) == 35
    ports = _ports_of_the_fixtures(fleet, profile)
    assert serving[-6:-2] == ["--transport", "streamable-http", "--host", "127.0.0.1"]
    # The MCP config the onboarding reads lists exactly the fixture connectors, on loopback.
    config = json.loads((root / "config" / "mcp_config.json").read_text())["mcpServers"]
    assert set(config) == profile.connectors
    assert [spec["url"] for spec in config.values()] == [
        f"http://127.0.0.1:{port}/mcp" for port in ports
    ]
    # Provisioning, then the onboarding through the production operation, arbora-city profile only.
    assert [c[4] for c in ran] == ["provision-semantic-content", "onboard-fleet"]
    assert ran[1][-1] == "--arbora-city"
    assert summary["fleet"] == sorted(profile.connectors, key=summary["fleet"].index)
    assert len(summary["fleet"]) == 35


@pytest.mark.spec("ARBORA-DEPLOY-R019.8")
@pytest.mark.parametrize(
    ("override", "expected"),
    [
        pytest.param(
            {"catalog_tools": lambda url: {}},
            "(missing)",
            id="no-tool-in-the-catalog",
        ),
        pytest.param(
            {"in_fixture_mode": _all_but_the_bank},
            "bank (not fixture mode)",
            id="not-fixture-mode",
        ),
        pytest.param(
            {"proven_releases": lambda url: frozenset({"fixture-bank"})},
            "fixture-arcade (release not proven)",
            id="release-not-proven",
        ),
        pytest.param(
            {"listening": lambda port: False},
            "(down)",
            id="connector-down",
        ),
    ],
)
def test_a_missing_down_or_live_connector_refuses_fleet_incomplete_naming_it(
    tmp_path: Path, engine: CompositionEngine, override: dict[str, Any], expected: str
) -> None:
    root = tmp_path / "arbora-city"
    with pytest.raises(ArboraCityPrincipalRefusal) as refused:
        arbora_city.up(
            _args(root),
            engine,
            hold=False,
            launcher=_Recorder(),
            probes=healthy_probes(**override),
        )
    assert refused.value.code == "ARBORA_CITY_FLEET_INCOMPLETE"
    assert expected in str(refused.value)
    # The failed start leaves the run Failed, and down removes what was started.
    assert json.loads((root / "arbora-city-run.json").read_text()) == {
        "state": "Failed"
    }
    assert (
        arbora_city.down(
            _args(root), engine, terminate=lambda pid: None, proof=NOTHING_REMAINS
        )
        is True
    )


@pytest.mark.spec("ARBORA-DEPLOY-R019.28")
def test_the_fleet_is_onboarded_before_the_serving_process_starts(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    order: list[str] = []

    def launch(command: Sequence[str], environment: Mapping[str, str]) -> int:
        order.append("connector" if "serve" in command else "serving")
        return 1000 + len(order)

    def run(command: Sequence[str], environment: Mapping[str, str]) -> int:
        order.append(command[4])
        return 0

    root = tmp_path / "arbora-city"
    probes = healthy_probes(run=run)
    arbora_city.up(_args(root), engine, hold=False, launcher=launch, probes=probes)
    assert order[35:] == ["provision-semantic-content", "onboard-fleet", "serving"]
    assert set(order[:35]) == {"connector"}


@pytest.mark.spec("ARBORA-DEPLOY-R019.8")
def test_a_failed_onboarding_command_refuses_and_names_it(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    probes = healthy_probes(
        run=lambda command, env: 0 if "provision" in command[4] else 1
    )
    with pytest.raises(ArboraCityPrincipalRefusal, match="onboard-fleet failed"):
        arbora_city.up(
            _args(tmp_path / "arbora-city"),
            engine,
            hold=False,
            launcher=_Recorder(),
            probes=probes,
        )


@pytest.mark.spec("ARBORA-DEPLOY-R019.8")
def test_a_manifest_role_without_a_profile_entry_refuses_before_any_process_starts(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    manifest = city_manifest()
    manifest["roles"].append(
        {"key": "casino", "capabilityAnchors": [], "classAnchors": []}
    )
    launcher = _Recorder()
    with pytest.raises(Exception, match="casino") as refused:
        arbora_city.up(
            _args(tmp_path / "arbora-city"),
            engine,
            hold=False,
            launcher=launcher,
            probes=healthy_probes(manifest=lambda: manifest),
        )
    assert getattr(refused.value, "code", "") == "COVERAGE_GAP"
    assert launcher.launched == []


@pytest.mark.spec("ARBORA-DEPLOY-R019.8")
def test_up_onboards_every_profile_in_fixture_mode_and_covers_the_manifest(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    """The coverage check is the connector SDK's own, over the bundled fixture descriptors."""
    pytest.importorskip(
        "scion_sdk.fixtures.coverage",
        reason="the installed connector SDK has no fixture fleet (needs scion-sdk 0.14 or later)",
    )
    probes = healthy_probes(covered=arbora_city._check_coverage)
    summary = arbora_city.up(
        _args(tmp_path / "arbora-city"),
        engine,
        hold=False,
        launcher=_Recorder(),
        probes=probes,
    )
    assert len(summary["fleet"]) == 35


class _FakeReply:
    """One canned census page, the reply ``urlopen`` hands the probe."""

    def __init__(self, payload: dict[str, Any]) -> None:
        import io

        self._stream = io.BytesIO(json.dumps(payload).encode())

    def __enter__(self) -> Any:
        return self._stream

    def __exit__(self, *exc_info: object) -> Literal[False]:
        return False


def _census(*rows: tuple[str, int], next_cursor: str | None) -> dict[str, Any]:
    """One served census page: the route envelope around the operation's answer.

    The served route answers ``{"ok": true, "result": <the answer>, "meta": ...}``
    and the census operation's answer carries ``servers`` and ``next_cursor``
    under ``value`` — the shape the real arbora-city loopback run answered.
    """
    return {
        "ok": True,
        "result": {
            "value": {
                "items": [],
                "servers": [
                    {"server": server, "surfaces": {"tools": {"count": count}}}
                    for server, count in rows
                ],
                "next_cursor": next_cursor,
            }
        },
        "meta": {"api_version": "v1"},
    }


@pytest.mark.spec("ARBORA-DEPLOY-R019.8")
def test_the_catalog_probe_follows_every_census_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The probe reads the census within its contract: paged by cursor, not one big list."""
    pages = [
        _census(("fixture-a", 2), next_cursor="fixture-a"),
        _census(("fixture-b", 1), next_cursor=None),
    ]
    sent: list[dict[str, Any]] = []

    def urlopen(request: Any, timeout: float) -> _FakeReply:
        sent.append(json.loads(request.data))
        return _FakeReply(pages[len(sent) - 1])

    monkeypatch.setattr(arbora_city.urllib.request, "urlopen", urlopen)
    assert arbora_city._catalog_tools("http://127.0.0.1:1/mcp") == {
        "fixture-a": 2,
        "fixture-b": 1,
    }
    assert sent[0] == {"summary": True, "limit": 100}
    assert sent[1] == {"summary": True, "limit": 100, "cursor": "fixture-a"}


@pytest.mark.spec("ARBORA-DEPLOY-R019.8")
def test_the_catalog_probe_stops_on_a_cursor_it_has_seen(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A census that repeats a named cursor ends the read instead of looping."""
    page = _census(("fixture-a", 1), next_cursor="fixture-a")
    calls = 0

    def urlopen(request: Any, timeout: float) -> _FakeReply:
        nonlocal calls
        calls += 1
        return _FakeReply(page)

    monkeypatch.setattr(arbora_city.urllib.request, "urlopen", urlopen)
    assert arbora_city._catalog_tools("http://127.0.0.1:1/mcp") == {"fixture-a": 1}
    assert calls == 2


def _warming_error(url: str) -> urllib.error.HTTPError:
    """The served API's typed warm-up refusal, as the real route answers it."""
    from http.client import HTTPMessage

    return urllib.error.HTTPError(url, 503, "Service Unavailable", HTTPMessage(), None)


@pytest.mark.spec("ARBORA-DEPLOY-R019.8")
def test_the_proof_waits_out_a_warming_catalog_before_it_reads_the_census(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    """The one-shot onboarding can finish before the serving catalog does; the proof waits it out."""
    counts = {f"fixture-{role['key']}": 1 for role in city_manifest()["roles"]}
    calls = 0

    def warming_then_ready(url: str) -> dict[str, int]:
        nonlocal calls
        calls += 1
        if calls <= 2:
            raise _warming_error(url)
        return counts

    summary = arbora_city.up(
        _args(tmp_path / "arbora-city"),
        engine,
        hold=False,
        launcher=_Recorder(),
        probes=healthy_probes(catalog_tools=warming_then_ready, timeout_s=5.0),
    )
    assert calls == 3
    assert len(summary["fleet"]) == 35


@pytest.mark.spec("ARBORA-DEPLOY-R019.8")
def test_the_proof_waits_until_the_census_holds_the_whole_fleet(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    """A catalog read during the onboarding holds a part of the fleet; the proof waits for the rest."""
    counts = {f"fixture-{role['key']}": 1 for role in city_manifest()["roles"]}
    answers = [dict(list(counts.items())[:9]), counts]

    summary = arbora_city.up(
        _args(tmp_path / "arbora-city"),
        engine,
        hold=False,
        launcher=_Recorder(),
        probes=healthy_probes(catalog_tools=lambda url: answers.pop(0), timeout_s=5.0),
    )
    assert not answers
    assert len(summary["fleet"]) == 35


@pytest.mark.spec("ARBORA-DEPLOY-R019.8")
def test_a_census_never_ready_refuses_every_profile_missing(
    tmp_path: Path, engine: CompositionEngine
) -> None:
    """A census unavailable past the deadline proves no tool: every profile reads missing."""
    root = tmp_path / "arbora-city"

    def never_ready(url: str) -> dict[str, int]:
        raise _warming_error(url)

    with pytest.raises(ArboraCityPrincipalRefusal) as refused:
        arbora_city.up(
            _args(root),
            engine,
            hold=False,
            launcher=_Recorder(),
            probes=healthy_probes(catalog_tools=never_ready),
        )
    assert refused.value.code == "ARBORA_CITY_FLEET_INCOMPLETE"
    assert str(refused.value).count("(missing)") == 35
    # The failed start leaves the run Failed, and down removes what was started.
    assert json.loads((root / "arbora-city-run.json").read_text()) == {
        "state": "Failed"
    }
    assert (
        arbora_city.down(
            _args(root), engine, terminate=lambda pid: None, proof=NOTHING_REMAINS
        )
        is True
    )
