"""The sandbox onboards the fixture fleet and proves it covers the city (R019.8)."""

from __future__ import annotations

import importlib.util
import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from arbora.deployment import sandbox
from arbora.deployment.sandbox_fleet import load_sandbox_profile
from arbora.identity.sandbox_principal import SandboxPrincipalRefusal
from tests.deployment.sandbox_stack import A2A_SKIP, FIXTURE_FLEET_SKIP

_HAS_FIXTURE_FLEET = importlib.util.find_spec("scion_sdk.fixtures") is not None


@pytest.mark.spec("ARBORA-DEPLOY-R019.8")
def test_a_down_or_live_fixture_connector_is_named_in_the_refusal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profile = load_sandbox_profile()
    checked: list[int] = []
    # The SDK coverage check is the SDK's own row (SCION-CONNECTOR-CONTROL-R932).
    monkeypatch.setattr(sandbox, "check_coverage", lambda e: checked.append(len(e)))
    launched: list[tuple[list[str], dict[str, str]]] = []

    def launcher(command: Sequence[str], environment: Mapping[str, str]) -> int:
        launched.append((list(command), dict(environment)))
        return 1000 + len(launched)

    first, second, third = (e.server for e in profile.entries[:3])

    def prober(urls: Mapping[str, str], timeout: float) -> dict[str, Any]:
        return {n: (OSError("down") if n == first else 3) for n in urls}

    def health(urls: Mapping[str, str]) -> dict[str, bool]:
        assert first not in urls  # a connector that is down is not asked again
        return {n: n != second for n in urls}

    recorded: list[tuple[int, int]] = []
    with pytest.raises(SandboxPrincipalRefusal) as refused:
        sandbox.start_fixture_fleet(
            tmp_path,
            "tcp://127.0.0.1:19100",
            sandbox.Seams(launcher=launcher, prober=prober, health=health),
            lambda pid, port: recorded.append((pid, port)),
        )
    assert refused.value.code == "SANDBOX_FLEET_INCOMPLETE"
    assert f"{first} down" in str(refused.value)
    assert f"{second} not in fixture mode" in str(refused.value)
    assert third not in str(refused.value)
    assert checked == [len(profile.entries)]
    # Every started connector is recorded, so down stops it after the refusal.
    assert [port for _, port in recorded] == [e.port for e in profile.entries]
    command, environment = launched[0]
    assert command[1:] == [
        "-m",
        "scion_sdk.fixtures.fleet",
        "serve",
        profile.entries[0].profile,
        "--port",
        str(profile.entries[0].port),
    ]
    assert environment["GRAPH_SERVICE_ENDPOINTS"] == "tcp://127.0.0.1:19100"


@pytest.mark.spec("ARBORA-DEPLOY-R019.8")
def test_the_config_lists_each_fixture_and_the_catalog_must_list_its_tools(
    tmp_path: Path,
) -> None:
    urls = {"fixture-bank": "http://127.0.0.1:18102/mcp"}
    written = json.loads(sandbox.write_mcp_config(tmp_path, urls).read_text())
    assert written == {
        "mcpServers": {
            "fixture-bank": {
                "url": "http://127.0.0.1:18102/mcp",
                "transport": "streamable-http",
            }
        }
    }
    with pytest.raises(SandboxPrincipalRefusal) as wide:
        sandbox.write_mcp_config(tmp_path, {"fixture-bank": "http://0.0.0.0:1/mcp"})
    assert wide.value.code == "SANDBOX_NOT_LOOPBACK"

    def door(verb: str, op: str, params: Mapping[str, Any]) -> Any:
        assert (verb, op) == ("find", "fleet.catalog.list")
        return {"items": [{"server": "fixture-bank", "name": "accounts_list"}]}

    sandbox.require_fleet_catalog(["fixture-bank"], door)
    with pytest.raises(SandboxPrincipalRefusal) as refused:
        sandbox.require_fleet_catalog(["fixture-bank", "fixture-port"], door)
    assert refused.value.code == "SANDBOX_FLEET_INCOMPLETE"
    assert "fixture-port missing" in str(refused.value)


@pytest.mark.spec("ARBORA-DEPLOY-R019.8")
def test_the_coverage_check_is_the_connector_sdks() -> None:
    entries = load_sandbox_profile().entries
    if _HAS_FIXTURE_FLEET:
        sandbox.check_coverage(entries)
        with pytest.raises(SandboxPrincipalRefusal) as gap:
            sandbox.check_coverage(entries[1:])
        assert f"role:{entries[0].role}" in str(gap.value)
    else:
        with pytest.raises(SandboxPrincipalRefusal) as absent:
            sandbox.check_coverage(entries)
        assert absent.value.code == "SANDBOX_FLEET_INCOMPLETE"
        assert "SCION-CONNECTOR-CONTROL-R932" in str(absent.value)


@pytest.mark.real_boot
@pytest.mark.timeout(900)
@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="boots the real stack")
@pytest.mark.skipif(not _HAS_FIXTURE_FLEET, reason=FIXTURE_FLEET_SKIP)
@pytest.mark.spec("ARBORA-DEPLOY-R019.8")
@pytest.mark.skip(reason=A2A_SKIP)
def test_up_onboards_every_profile_in_fixture_mode_and_covers_the_manifest(
    tmp_path: Path,
) -> None:
    from arbora.deployment.sandbox_driver import LoopbackDoor
    from tests.deployment.sandbox_stack import booted_sandbox

    root = tmp_path / "sandbox"
    with booted_sandbox(root, sandbox._free_port(), "--fixture-fleet") as (_, summary):
        servers = sorted(e.server for e in load_sandbox_profile().entries)
        assert summary["fixture_fleet"] == servers
        value = LoopbackDoor(str(summary["mcp_url"]))(
            "find",
            "fleet.catalog.list",
            {"servers": servers, "kinds": ["tool"], "limit": 1000},
        )
        assert {item["server"] for item in value["items"]} == set(servers)
        config = json.loads((root / sandbox.CONFIG_DIR / "mcp_config.json").read_text())
        urls = {n: e["url"] for n, e in config["mcpServers"].items()}
        assert sandbox._fixture_health(urls) == dict.fromkeys(servers, True)
