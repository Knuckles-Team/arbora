"""``up --fleet`` starts a profile's connectors on loopback; flags and the MCP URL (R019.12, R019.13)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.deployment import sandbox
from arbora.deployment.sandbox_fleet import ConnectorLaunch, SandboxFleetProfile
from arbora.mcp_server import composition
from arbora.mcp_server.sandbox_cli import CompositionEngine

PROFILE = SandboxFleetProfile(
    connectors=frozenset({"alpha", "beta", "gamma"}),
    launches=(
        ConnectorLaunch("alpha", "alpha-pkg", "alpha-mcp"),
        ConnectorLaunch("beta", "beta-pkg[mcp]", "beta-mcp"),
    ),
    name="test",
)


@pytest.fixture
def stack(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    monkeypatch.setattr(
        composition,
        "ensure_local_engine",
        lambda config, _a: SimpleNamespace(address=f"127.0.0.1:{config.port}"),
    )
    monkeypatch.setattr(composition, "stand_down_engine", lambda *_: None)
    monkeypatch.setattr(sandbox, "resolve_engine", lambda *a, **k: "pinned")
    monkeypatch.setattr(sandbox, "load_sandbox_profile", lambda name: PROFILE)
    monkeypatch.setenv("GITHUB_TOKEN", "operator-credential")
    launched: list[Any] = []
    return launched


def _args(tmp_path: Path, **extra: Any) -> argparse.Namespace:
    values: dict[str, Any] = {
        "root": str(tmp_path / "root"),
        "principal": "operator",
        "second_tenant_principal": None,
        "engine_port": 19600,
        "port": 19601,
        "webui_port": 19602,
        "store": None,
        "fleet": "test",
    }
    values.update(extra)
    return argparse.Namespace(**values)


def _launcher(launched: list[Any]) -> sandbox.Launcher:
    def launch(item: sandbox.Launch) -> int:
        launched.append(item)
        return 700000 + len(launched)

    return launch


@pytest.mark.spec("ARBORA-DEPLOY-R019.12")
def test_up_with_a_profile_writes_loopback_config_and_reports_each_connector(
    tmp_path: Path, stack: list[Any]
) -> None:
    probed: dict[str, str] = {}

    def prober(urls: Any, timeout: float) -> dict[str, int]:
        probed.update(urls)
        return {"alpha": 12, "beta": 3}

    args = _args(tmp_path)
    summary = sandbox.up(
        args, CompositionEngine(), hold=False, launcher=_launcher(stack), prober=prober
    )

    connectors, serving = stack[:2], stack[2]
    for item, script in zip(connectors, ["alpha-mcp", "beta-mcp"], strict=True):
        assert item.command[:4][3] == script
        assert item.command[item.command.index("--host") + 1] == "127.0.0.1"
        assert item.command[item.command.index("--auth-type") + 1] == "none"
        # A connector inherits no operator credential.
        assert "GITHUB_TOKEN" not in item.environment
        assert item.environment["GRAPH_SERVICE_ENDPOINTS"] == "tcp://127.0.0.1:19600"
    root = Path(args.root)
    config = json.loads((root / "config" / "mcp_config.json").read_text())
    assert set(config["mcpServers"]) == {"alpha", "beta"}
    for name, entry in config["mcpServers"].items():
        assert entry["url"] == probed[name]
        assert entry["url"].startswith("http://127.0.0.1:")
        assert entry["transport"] == "streamable-http"
    assert serving.environment["ARBORA_CONFIG_DIR"] == str(root / "config")
    assert summary["fleet"] == [
        {"name": "alpha", "state": "ready", "tools": 12, "url": probed["alpha"]},
        {"name": "beta", "state": "ready", "tools": 3, "url": probed["beta"]},
        {"name": "gamma", "state": "failed", "tools": 0, "error": "not_launchable"},
    ]
    assert summary["state"] == "running"
    assert "operator-credential" not in json.dumps(summary)
    assert sandbox.down(args, CompositionEngine(), terminate=lambda pid: None) is True


@pytest.mark.spec("ARBORA-DEPLOY-R019.12")
def test_a_failed_connector_is_reported_and_never_fatal(
    tmp_path: Path, stack: list[Any]
) -> None:
    def prober(urls: Any, timeout: float) -> dict[str, int | BaseException]:
        return {"alpha": TimeoutError("no answer"), "beta": 5}

    args = _args(tmp_path)
    summary = sandbox.up(
        args, CompositionEngine(), hold=False, launcher=_launcher(stack), prober=prober
    )
    states = {entry["name"]: entry for entry in summary["fleet"]}
    assert states["alpha"] == {
        "name": "alpha",
        "state": "failed",
        "tools": 0,
        "error": "TimeoutError",
    }
    assert states["beta"]["state"] == "ready"
    config = json.loads((Path(args.root) / "config" / "mcp_config.json").read_text())
    assert set(config["mcpServers"]) == {"beta"}
    # The serving process still starts; the sandbox runs.
    assert summary["state"] == "running" and len(stack) == 3
    assert sandbox.down(args, CompositionEngine(), terminate=lambda pid: None) is True


@pytest.mark.spec("ARBORA-DEPLOY-R019.13")
def test_port_and_store_flags_and_the_mcp_url(tmp_path: Path, stack: list[Any]) -> None:
    named = tmp_path / "kept-store"
    args = _args(tmp_path, fleet=None, store=str(named), port=19611)
    summary = sandbox.up(
        args, CompositionEngine(), hold=False, launcher=_launcher(stack)
    )
    assert summary["mcp_url"] == "http://127.0.0.1:19611/mcp"
    assert summary["serving"] == "127.0.0.1:19611"
    assert summary["store"] == str(named)
    assert summary["fleet"] == [] and summary["fleet_profile"] is None
    # No profile: only the serving process starts, and the config has no entry.
    assert len(stack) == 1 and "19611" in stack[0].command
    config = json.loads((Path(args.root) / "config" / "mcp_config.json").read_text())
    assert config == {"mcpServers": {}}
    assert sandbox.down(args, CompositionEngine(), terminate=lambda pid: None) is True
    assert named.is_dir()  # a named store is kept

    fresh_args = _args(tmp_path, fleet=None, port=19612)
    fresh = sandbox.up(
        fresh_args, CompositionEngine(), hold=False, launcher=_launcher(stack)
    )
    assert sandbox.down(fresh_args, CompositionEngine(), terminate=lambda pid: None)
    assert not Path(fresh["store"]).exists()  # a fresh store is deleted
