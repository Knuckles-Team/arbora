"""``arbora plugin connector`` edits only the fleet file (ARBORA-HARNESS-PLUGINS-R016.4)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from arbora.core.settings import mcp_config_path
from arbora.harness_plugins import cli
from arbora.harness_plugins import connectors as conn

REGISTRY = (
    conn.ConnectorEntry("alpha", "alpha-mcp", "1.2.3", ("ALPHA_URL",)),
    conn.ConnectorEntry("beta", "beta-mcp", "0.4.0"),
)


@pytest.fixture
def fleet(home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("ARBORA_CONFIG_DIR", str(home / "arbora-config"))
    monkeypatch.setattr(conn, "registered_connectors", lambda: REGISTRY)
    return mcp_config_path()


def _files(home: Path) -> list[Path]:
    return sorted(p for p in home.rglob("*") if p.is_file())


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.4")
def test_add_list_remove_edit_only_the_fleet_file(
    fleet: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = _files(home)
    assert cli.main(["connector", "add", "alpha"]) == 0
    assert cli.main(["connector", "add", "beta"]) == 0
    assert set(_files(home)) - set(before) == {fleet}
    document = json.loads(fleet.read_text())
    assert set(document["mcpServers"]) == {"alpha", "beta"}
    child = document["mcpServers"]["alpha"]
    assert child == {
        "command": "uvx",
        "args": ["alpha-mcp@1.2.3", "--transport", "stdio"],
    }
    assert "env" not in child
    capsys.readouterr()
    assert cli.main(["connector", "list"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [(r["name"], r["package"]) for r in rows] == [
        ("alpha", "alpha-mcp"),
        ("beta", "beta-mcp"),
    ]
    assert all("digest" in r for r in rows)
    assert cli.main(["connector", "remove", "alpha"]) == 0
    assert list(json.loads(fleet.read_text())["mcpServers"]) == ["beta"]
    assert cli.main(["connector", "remove", "alpha"]) == 0
    assert set(_files(home)) - set(before) == {fleet}


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.4")
def test_unknown_connector_refuses_and_writes_nothing(
    fleet: Path, home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    before = _files(home)
    assert cli.main(["connector", "add", "nope"]) == 2
    assert "CONNECTOR_UNKNOWN" in capsys.readouterr().err
    assert _files(home) == before and not fleet.exists()
