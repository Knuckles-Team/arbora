"""The sandbox fleet file holds named profiles (R019.11)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from arbora.deployment.sandbox_fleet import (
    SandboxProfileError,
    load_sandbox_profile,
    profile_names,
)

#: Configuration names a credential-free profile must never set.
_CREDENTIAL_WORDS = ("TOKEN", "SECRET", "PASSWORD", "API_KEY")


def _write(tmp_path: Path, body: object) -> Path:
    target = tmp_path / "fleet.json"
    target.write_text(json.dumps(body), encoding="utf-8")
    return target


@pytest.mark.spec("ARBORA-DEPLOY-R019.11")
def test_profiles_load_by_name_and_refuse_unknown_or_malformed(tmp_path: Path) -> None:
    assert {"fixture", "city-local"} <= set(profile_names())
    # onboard-fleet --sandbox reads the fixture profile by default.
    assert load_sandbox_profile().name == "fixture"
    assert load_sandbox_profile().connectors == frozenset(
        {"sql-mcp", "vector-mcp", "audio-transcriber-mcp"}
    )

    with pytest.raises(SandboxProfileError) as unknown:
        load_sandbox_profile(name="nope")
    assert unknown.value.code == "SANDBOX_FLEET_PROFILE_UNKNOWN"
    assert "city-local" in str(unknown.value)

    malformed = [
        {"version": 1, "connectors": ["a"]},
        {"version": 2, "profiles": {}},
        {"version": 2, "profiles": {"p": {"connectors": []}}},
        {
            "version": 2,
            "profiles": {"p": {"connectors": [{"name": "a"}, {"name": "a"}]}},
        },
        {
            "version": 2,
            "profiles": {"p": {"connectors": [{"name": "a", "package": "a"}]}},
        },
        {"version": 2, "profiles": {"p": {"connectors": [{"name": "a", "env": {}}]}}},
    ]
    for body in malformed:
        with pytest.raises(SandboxProfileError) as refused:
            load_sandbox_profile(_write(tmp_path, body), name="p")
        assert refused.value.code == "SANDBOX_FLEET_PROFILE_INVALID", body


@pytest.mark.spec("ARBORA-DEPLOY-R019.11")
def test_city_local_entries_are_launchable_and_need_no_credential() -> None:
    profile = load_sandbox_profile(name="city-local")
    assert profile.connectors == frozenset(
        {
            "repository-manager",
            "systems-manager",
            "tunnel-manager",
            "sql-mcp",
            "vector-mcp",
            "data-science-mcp",
            "archimate-mcp",
        }
    )
    assert {launch.name for launch in profile.launches} == profile.connectors
    for launch in profile.launches:
        command = launch.command(19500)
        assert command[:4] == ["uvx", "--from", launch.package, launch.script]
        assert command[command.index("--host") + 1] == "127.0.0.1"
        assert command[command.index("--auth-type") + 1] == "none"
        assert command[command.index("--transport") + 1] == "streamable-http"
        assert not any(
            word in part.upper() for part in command for word in _CREDENTIAL_WORDS
        )
