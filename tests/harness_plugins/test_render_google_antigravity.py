"""The google-antigravity renderer (ARBORA-HARNESS-PLUGINS-R028)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from arbora.core.harness_profiles import profile
from arbora.harness_plugins.compose import compose_bundle
from arbora.harness_plugins.render import render
from arbora.harness_plugins.validate import validate_tree
from tests.harness_plugins.conftest import ENDPOINT


def _tree(harness: str, skill_root: Path, tmp_path: Path) -> Path:
    tree = tmp_path / harness
    render(
        compose_bundle(profile(harness), base_url=ENDPOINT, skill_roots=[skill_root]),
        tree,
    )
    return tree


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R028")
def test_layout_hooks_and_mcp_entry(skill_root: Path, tmp_path: Path) -> None:
    tree = _tree("google-antigravity", skill_root, tmp_path)
    assert (tree / "plugin.json").is_file()
    # The harness ignores .mcp.json; the door lives in mcp_config.json.
    assert not (tree / ".mcp.json").exists()
    server = json.loads((tree / "mcp_config.json").read_text())["mcpServers"]["arbora"]
    assert server == {
        "serverUrl": ENDPOINT + "/mcp",
        "oauth": {"clientId": "arbora-native-mcp"},
    }
    # hooks.json holds one named hook group; SessionStart takes flat handlers.
    hooks = json.loads((tree / "hooks.json").read_text())
    assert sorted(hooks) == ["arbora"]
    events = hooks["arbora"]
    assert sorted(events) == ["SessionStart"]
    (handler,) = events["SessionStart"]
    assert handler == {
        "type": "command",
        "command": "arbora plugin hook first_prompt --harness google-antigravity",
        "timeout": 10,
    }
    # The harness documents no compaction and no session end event, the
    # harness ignores a commands directory.
    assert "PreCompact" not in events and "SessionEnd" not in events
    assert not (tree / "commands").exists()
    assert validate_tree("google-antigravity", tree) == []
