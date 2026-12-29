"""The harness-neutral composer (ARBORA-HARNESS-PLUGINS-R001.2, R003.1)."""

from __future__ import annotations

from pathlib import Path

import pytest

from arbora.core import always_on
from arbora.core.harness_profiles import NATIVE_CLIENT_ID, Lifecycle, profile
from arbora.harness_plugins.compose import (
    LocalDoor,
    RemoteDoor,
    SkillMissing,
    compose_bundle,
)
from tests.harness_plugins.conftest import ENDPOINT


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R001.2")
def test_bundle_carries_the_declared_skills_and_the_extras(skill_root: Path) -> None:
    spec = compose_bundle(
        profile("claude-code"),
        base_url=ENDPOINT,
        skills=["extra-skill"],
        skill_roots=[skill_root],
    )
    assert [s.name for s in spec.skills] == sorted([*always_on.names(), "extra-skill"])
    assert {c.name for c in spec.commands} == {"handoff", "resume"}
    assert [h.op for h in spec.hooks] == [
        "workstream.attach",
        "workstream.checkpoint",
        "workstream.detach",
        "skills.telemetry.ingest",
    ]
    assert not hasattr(spec, "prompts")
    default = compose_bundle(
        profile("claude-code"), base_url=ENDPOINT, skill_roots=[skill_root]
    )
    assert [s.name for s in default.skills] == sorted(always_on.names())
    codex = compose_bundle(
        profile("codex"), base_url=ENDPOINT, skill_roots=[skill_root]
    )
    assert Lifecycle.SESSION_END not in {h.point for h in codex.hooks}
    with pytest.raises(SkillMissing, match="nope"):
        compose_bundle(
            profile("opencode"),
            base_url=ENDPOINT,
            skills=["nope"],
            skill_roots=[skill_root],
        )


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R003.1")
def test_mcp_entry_names_native_client_and_profile_callback(skill_root: Path) -> None:
    for harness in (
        "claude-code",
        "opencode",
        "codex",
        "grok",
        "devin",
        "google-antigravity",
    ):
        spec = compose_bundle(
            profile(harness), base_url=ENDPOINT + "/", skill_roots=[skill_root]
        )
        door = spec.door
        assert isinstance(door, RemoteDoor)
        assert door.url == ENDPOINT + "/mcp"
        assert door.client_id == NATIVE_CLIENT_ID
        assert door.callback == profile(harness).callback
        assert door.callback_port == profile(harness).callback_port
        assert not any("token" in repr(v).lower() for v in vars(door).values())


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.1")
def test_no_endpoint_selects_the_local_stdio_door(skill_root: Path) -> None:
    for harness in (
        "claude-code",
        "opencode",
        "codex",
        "grok",
        "devin",
        "google-antigravity",
    ):
        spec = compose_bundle(profile(harness), skill_roots=[skill_root])
        assert spec.door == LocalDoor("arbora", ("--transport", "stdio"))
    layer_only = compose_bundle(
        profile("claude-code"), door_url=ENDPOINT, skill_roots=[skill_root]
    )
    assert isinstance(layer_only.door, RemoteDoor)
    assert layer_only.door.url == ENDPOINT + "/mcp"


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.1")
def test_endpoint_flag_beats_the_layer_key(skill_root: Path) -> None:
    spec = compose_bundle(
        profile("claude-code"),
        base_url=ENDPOINT,
        door_url="https://layer.example.test",
        skill_roots=[skill_root],
    )
    assert isinstance(spec.door, RemoteDoor)
    assert spec.door.url == ENDPOINT + "/mcp"
