"""The devin renderer (ARBORA-HARNESS-PLUGINS-R027)."""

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


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R027")
def test_layout_hooks_and_mcp_entry(skill_root: Path, tmp_path: Path) -> None:
    tree = _tree("devin", skill_root, tmp_path)
    assert (tree / ".devin-plugin/plugin.json").is_file()
    server = json.loads((tree / ".mcp.json").read_text())["mcpServers"]["arbora"]
    assert server == {
        "url": ENDPOINT + "/mcp",
        "transport": "http",
        "oauthClientId": "arbora-native-mcp",
    }
    # The devin hook file holds top-level event keys, with no wrapper.
    hooks = json.loads((tree / "hooks/hooks.json").read_text())
    assert "hooks" not in hooks
    assert sorted(hooks) == ["PreCompact", "SessionEnd", "UserPromptSubmit"]
    for event, point in (
        ("UserPromptSubmit", "first_prompt"),
        ("PreCompact", "before_compaction"),
        ("SessionEnd", "session_end"),
    ):
        (group,) = hooks[event]
        assert group["matcher"] == ""
        (handler,) = group["hooks"]
        assert handler == {
            "type": "command",
            "command": f"arbora plugin hook {point} --harness devin",
            "timeout": 10,
        }
    # The harness has no commands part, and its skill tool is the lowercase
    # ``skill``, so no skill-end hook renders.
    assert not (tree / "commands").exists()
    assert "PostToolUse" not in hooks
    assert validate_tree("devin", tree) == []
