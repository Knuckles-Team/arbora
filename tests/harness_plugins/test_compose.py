"""The harness-neutral composer (ARBORA-HARNESS-PLUGINS-R001.2, R003.1)."""

from __future__ import annotations

from pathlib import Path

import pytest

from arbora.core.harness_profiles import NATIVE_CLIENT_ID, Lifecycle, profile
from arbora.harness_plugins.compose import (
    DOOR_SKILLS,
    AgentDef,
    RemoteDoor,
    SkillMissing,
    compose_bundle,
)
from tests.harness_plugins.conftest import ENDPOINT


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R001.2")
def test_bundle_holds_door_skills_agents_and_no_prompt_copy(skill_root: Path) -> None:
    agents = [AgentDef("reviewer", "Reviews a diff", "code-reviewer")]
    spec = compose_bundle(
        profile("claude-code"),
        base_url=ENDPOINT,
        skills=["extra-skill"],
        agents=agents,
        skill_roots=[skill_root],
    )
    assert [s.name for s in spec.skills] == sorted([*DOOR_SKILLS, "extra-skill"])
    assert spec.agents == tuple(agents)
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
    assert [s.name for s in default.skills] == sorted(DOOR_SKILLS)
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
    for harness in ("claude-code", "opencode", "codex", "grok"):
        spec = compose_bundle(
            profile(harness), base_url=ENDPOINT + "/", skill_roots=[skill_root]
        )
        assert isinstance(spec.door, RemoteDoor)
        assert spec.door.url == ENDPOINT + "/mcp"
        assert spec.door.client_id == NATIVE_CLIENT_ID
        assert spec.door.callback == profile(harness).callback
        assert spec.door.callback_port == profile(harness).callback_port
        assert not any("token" in repr(v).lower() for v in vars(spec.door).values())


def _mcp(path: Path) -> dict:
    import json

    return json.loads((path / ".mcp.json").read_text())["mcpServers"]["arbora"]


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.1")
def test_no_endpoint_selects_the_local_stdio_door(
    home: Path, skill_root: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from arbora.harness_plugins import cli
    from arbora.harness_plugins.compose import LocalDoor

    spec = compose_bundle(profile("claude-code"), skill_roots=[skill_root])
    assert spec.door == LocalDoor("arbora", ("--transport", "stdio"))
    for harness in ("claude-code", "grok"):
        assert cli.main(["bundle", "--harness", harness, "--print-path"]) == 0
        server = _mcp(Path(capsys.readouterr().out.strip()))
        assert server == {"command": "arbora", "args": ["--transport", "stdio"]}


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.1")
def test_endpoint_flag_beats_the_layer_key(
    home: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from arbora.harness_plugins import cli

    layer = home / ".arbora" / "bundle.toml"
    layer.parent.mkdir(parents=True)
    layer.write_text('[door]\nurl = "https://layer.example.test"\n')

    def url(*extra: str) -> str:
        argv = ["bundle", "--harness", "claude-code", "--print-path", *extra]
        assert cli.main(argv) == 0
        return _mcp(Path(capsys.readouterr().out.strip()))["url"]

    assert url() == "https://layer.example.test/mcp"
    assert url("--endpoint", ENDPOINT) == ENDPOINT + "/mcp"
    layer.unlink()
    layer.parent.rmdir()
    assert cli.main(["bundle", "--harness", "claude-code", "--print-path"]) == 0
    assert "url" not in _mcp(Path(capsys.readouterr().out.strip()))
