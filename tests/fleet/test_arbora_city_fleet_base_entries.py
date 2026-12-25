"""The base connectors of the arbora-city fleet profile (ARBORA-FLEET-R085.3)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from arbora.deployment.arbora_city_fleet import (
    ArboraCityFleetRefused,
    ArboraCityProfileError,
    load_arbora_city_profile,
    on_ports,
)

FIXTURE = {"role": "bank", "server": "fixture-bank", "profile": "bank"}
BASE: dict[str, Any] = {
    "server": "notes-mcp",
    "package": "notes",
    "version": "1.2.3",
    "start": "notes.server:main",
    "tools": ["notes_read", "notes_write"],
    "settings": {"NOTES_ROOT": "{folder}", "NOTES_LABEL": "run={label}"},
}


def _write(tmp_path: Path, base: Any, version: int = 4) -> Path:
    path = tmp_path / "profile.json"
    path.write_text(json.dumps({"version": version, "base": base, "fleet": [FIXTURE]}))
    return path


@pytest.mark.spec("ARBORA-FLEET-R085.3")
def test_a_base_entry_is_closed_and_fills_no_role(tmp_path: Path) -> None:
    profile = load_arbora_city_profile(
        _write(tmp_path, [BASE]), {"roles": [{"key": "bank"}]}
    )
    assert profile.connectors == {"fixture-bank", "notes-mcp"}
    assert [e.server for e in profile.entries] == ["fixture-bank"]
    placed = on_ports(profile, [4001, 4002])
    assert (placed.entries[0].port, placed.base[0].port) == (4001, 4002)
    assert placed.without_base().connectors == {"fixture-bank"}
    # A base connector is not an entry of a city role.
    with pytest.raises(ArboraCityFleetRefused) as gap:
        load_arbora_city_profile(
            _write(tmp_path, [BASE]), {"roles": [{"key": "bank"}, {"key": "port"}]}
        )
    assert gap.value.code == "COVERAGE_GAP"


@pytest.mark.spec("ARBORA-FLEET-R085.3")
@pytest.mark.parametrize(
    "change",
    [
        {"kind": "base"},
        {"port": 4001},
        {"server": "fixture-notes"},
        {"version": ">=1.2"},
        {"start": "notes.server"},
        {"start": "os:system('x')"},
        {"cleanup": "not a function"},
        {"tools": []},
        {"tools": ["notes_read", "notes_read"]},
        {"tools": "notes_read"},
        {"settings": {"NOTES_ROOT": "{root}"}},
        {"settings": {"NOTES_TOKEN": "x"}},
        {"settings": {"NOTES_API_KEY": "x"}},
        {"settings": {"KUBECONFIG": "/x"}},
        {"settings": {"SSH_AUTH_SOCK": "/x"}},
        {"settings": {"HOME": "/x"}},
        {"settings": {"MCP_ENABLED_TOOLS": "*"}},
        {"repositories": 50},
        {"repositories": True},
    ],
    ids=lambda change: "-".join(f"{k}:{v}" for k, v in change.items())[:40],
)
def test_an_entry_outside_the_rules_refuses_and_is_named(
    tmp_path: Path, change: dict[str, Any]
) -> None:
    with pytest.raises(ArboraCityFleetRefused) as refused:
        load_arbora_city_profile(_write(tmp_path, [{**BASE, **change}]))
    assert refused.value.code == "ARBORA_CITY_FLEET_PROFILE_INVALID"
    assert refused.value.names == (change.get("server", "notes-mcp"),)


@pytest.mark.spec("ARBORA-FLEET-R085.3")
def test_a_repeated_entry_a_missing_field_and_an_older_version_refuse(
    tmp_path: Path,
) -> None:
    with pytest.raises(ArboraCityFleetRefused):
        load_arbora_city_profile(_write(tmp_path, [BASE, BASE]))
    for field in BASE:
        with pytest.raises(ArboraCityFleetRefused):
            load_arbora_city_profile(
                _write(tmp_path, [{k: v for k, v in BASE.items() if k != field}])
            )
    with pytest.raises(ArboraCityProfileError, match="version"):
        load_arbora_city_profile(_write(tmp_path, [], version=3))
    with pytest.raises(ArboraCityProfileError, match="base list"):
        load_arbora_city_profile(_write(tmp_path, None))
