"""``arbora plugin connector`` edits only the fleet file (ARBORA-HARNESS-PLUGINS-R016.4)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from arbora.core.settings import mcp_config_path
from arbora.harness_plugins import cli
from tests.harness_plugins.conftest import write_registry


def _snapshot(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in sorted(root.rglob("*"))
        if p.is_file()
    }


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.4")
def test_add_list_remove_edit_only_the_fleet_file(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_registry(home)
    fleet = mcp_config_path()
    fleet.parent.mkdir(parents=True, exist_ok=True)
    fleet.write_text(json.dumps({"mcpServers": {"kept": {"command": "kept"}}}))
    before = _snapshot(home)

    assert cli.main(["connector", "add", "alpha"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "connector": "alpha",
        "package": "alpha-mcp",
    }
    after = _snapshot(home)
    assert {k for k in after if after[k] != before.get(k)} == {
        fleet.relative_to(home).as_posix()
    }
    servers = json.loads(fleet.read_text())["mcpServers"]
    assert servers["alpha"] == {"command": "uvx", "args": ["alpha-mcp"]}
    assert servers["kept"] == {"command": "kept"}
    assert oct(fleet.stat().st_mode & 0o777) == "0o600"

    assert cli.main(["connector", "list"]) == 0
    listed = json.loads(capsys.readouterr().out)
    assert [(r["connector"], r["package"]) for r in listed] == [
        ("alpha", "alpha-mcp"),
        ("kept", ""),
    ]
    assert all(len(r["digest"]) == 64 for r in listed)

    assert cli.main(["connector", "remove", "alpha"]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "connector": "alpha",
        "removed": True,
    }
    assert cli.main(["connector", "remove", "alpha"]) == 0
    assert json.loads(capsys.readouterr().out)["removed"] is False
    assert json.loads(fleet.read_text())["mcpServers"] == {"kept": {"command": "kept"}}
    # No harness configuration was written at any step.
    assert not any(
        p.name in {".mcp.json", "opencode.json", ".claude.json"}
        for p in home.rglob("*")
        if p.is_file()
    )


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.4")
def test_unknown_connector_refuses_and_writes_nothing(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    write_registry(home)
    before = _snapshot(home)
    assert cli.main(["connector", "add", "nope"]) == 2
    assert "CONNECTOR_UNKNOWN" in capsys.readouterr().err
    assert _snapshot(home) == before
    assert not mcp_config_path().exists()
