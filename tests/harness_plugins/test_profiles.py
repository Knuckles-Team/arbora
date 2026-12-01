"""The closed harness profile table (ARBORA-HARNESS-PLUGINS-R001.1)."""

from __future__ import annotations

import pytest

from arbora.core.harness_profiles import PROFILES, HookKind, Lifecycle, Part, profile


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R001.1")
def test_profile_table_is_closed_and_complete() -> None:
    assert [p.id for p in PROFILES] == [
        "claude-code",
        "opencode",
        "codex",
        "grok",
        "hosted",
    ]
    with pytest.raises(KeyError):
        profile("devin")
    native = [p for p in PROFILES if p.id != "hosted"]
    hosted = profile("hosted")
    assert hosted.hook_kind is HookKind.NONE
    assert hosted.callback == "" and hosted.callback_port is None
    assert hosted.manifest is None and hosted.parts == {Part.SKILLS, Part.MCP}
    assert hosted.client_id == "arbora-hosted-mcp"
    for prof in native:
        assert prof.callback.startswith(("http://localhost:", "http://127.0.0.1:"))
        assert prof.callback_port is not None
        assert prof.callback_port > 1024
        assert prof.event(Lifecycle.FIRST_PROMPT) is not None
        assert {Part.SKILLS, Part.HOOKS, Part.MCP} <= prof.parts
        assert prof.door_configs and prof.skill_dirs
    assert len({p.callback for p in native}) == len(native)
    assert profile("claude-code").hook_kind is HookKind.MCP_TOOL
    assert {p.id for p in PROFILES if p.hook_kind is HookKind.COMMAND} == {
        "opencode",
        "codex",
        "grok",
    }
    assert profile("codex").event(Lifecycle.SESSION_END) is None
    from arbora.identity.client_contract import DEFAULT_NATIVE_REDIRECT_URIS

    for harness in ("claude-code", "opencode"):
        assert profile(harness).callback in DEFAULT_NATIVE_REDIRECT_URIS


@pytest.mark.spec("ARBORA-HOST-R008.6")
def test_every_profile_has_a_matrix_entry() -> None:
    from arbora.core.harness_profiles import TARGET_MATRIX

    assert [row["harness"] for row in TARGET_MATRIX] == [p.id for p in PROFILES]
    for row, prof in zip(TARGET_MATRIX, PROFILES, strict=True):
        assert row["parser"] in {"json", "toml"}
        assert row["mcp_entry_format"] and row["minimum_version"]
        assert all(part.isdigit() for part in row["minimum_version"].split("."))
        assert row["minimum_version"] == prof.minimum_version
