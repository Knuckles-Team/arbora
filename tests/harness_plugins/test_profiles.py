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
        "devin",
        "google-antigravity",
        "hosted",
    ]
    with pytest.raises(KeyError):
        profile("no-such-harness")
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
        "devin",
        "google-antigravity",
    }
    assert profile("codex").event(Lifecycle.SESSION_END) is None
    # The devin layout has no commands part and its skill tool is the lowercase
    # ``skill``, so no skill-end hook renders (R027).
    assert profile("devin").event(Lifecycle.SKILL_END) is None
    assert profile("devin").event(Lifecycle.BEFORE_COMPACTION) == "PreCompact"
    assert profile("devin").event(Lifecycle.SESSION_END) == "SessionEnd"
    assert Part.COMMANDS not in profile("devin").parts
    # The harness documents no compaction and no session end event (R028).
    antigravity = profile("google-antigravity")
    assert antigravity.event(Lifecycle.FIRST_PROMPT) == "SessionStart"
    assert antigravity.event(Lifecycle.BEFORE_COMPACTION) is None
    assert antigravity.event(Lifecycle.SESSION_END) is None
    assert antigravity.event(Lifecycle.SKILL_END) is None
    from arbora.identity.client_contract import DEFAULT_NATIVE_REDIRECT_URIS

    for prof in native:
        assert prof.callback in DEFAULT_NATIVE_REDIRECT_URIS


@pytest.mark.spec("ARBORA-HOST-R008.6")
def test_every_profile_has_a_matrix_entry() -> None:
    from arbora.core.harness_profiles import TARGET_MATRIX

    assert [row["harness"] for row in TARGET_MATRIX] == [p.id for p in PROFILES]
    for row, prof in zip(TARGET_MATRIX, PROFILES, strict=True):
        assert row["parser"] in {"json", "toml"}
        assert row["mcp_entry_format"] and row["minimum_version"]
        assert all(part.isdigit() for part in row["minimum_version"].split("."))
        assert row["minimum_version"] == prof.minimum_version
