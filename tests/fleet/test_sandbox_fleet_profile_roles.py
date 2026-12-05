"""The sandbox fleet profile holds one fixture profile per city role (ARBORA-FLEET-R085.2)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from arbora.deployment import sandbox_fleet
from arbora.deployment.sandbox_fleet import (
    PROFILE_PATH,
    SandboxFleetRefused,
    load_sandbox_profile,
)

MANIFEST_PATH = Path(__file__).parent / "fixtures" / "city_coverage_manifest.json"


def _manifest() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    return document


def _shipped() -> dict[str, Any]:
    document: dict[str, Any] = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    return document


def _write(tmp_path: Path, fleet: list[dict[str, Any]]) -> Path:
    path = tmp_path / "profile.json"
    path.write_text(json.dumps({"version": 2, "fleet": fleet}), encoding="utf-8")
    return path


@pytest.mark.spec("ARBORA-FLEET-R085.2")
def test_profile_has_one_entry_per_manifest_role_and_refuses_gaps(
    tmp_path: Path,
) -> None:
    manifest = _manifest()
    roles = [role["key"] for role in manifest["roles"]]
    profile = load_sandbox_profile(manifest=manifest)

    assert [e.role for e in profile.entries] == roles
    assert len(roles) == 35
    for entry in profile.entries:
        assert entry.server == f"fixture-{entry.role}"
        assert entry.profile == entry.role
        assert 1024 <= entry.port <= 65535
    assert profile.connectors == {f"fixture-{role}" for role in roles}
    assert len({e.port for e in profile.entries}) == len(roles)

    fleet = _shipped()["fleet"]
    # A manifest role without an entry is a COVERAGE_GAP naming each missing role.
    with pytest.raises(SandboxFleetRefused) as gap:
        load_sandbox_profile(
            _write(tmp_path, [e for e in fleet if e["role"] not in {"bank", "port"}]),
            manifest,
        )
    assert gap.value.code == "COVERAGE_GAP"
    assert gap.value.names == ("bank", "port")

    # An entry whose role is not in the manifest is invalid and names the entry.
    stray = {
        "role": "casino",
        "server": "fixture-casino",
        "profile": "casino",
        "port": 40000,
    }
    with pytest.raises(SandboxFleetRefused) as unknown:
        load_sandbox_profile(_write(tmp_path, [*fleet, stray]), manifest)
    assert unknown.value.code == "SANDBOX_FLEET_PROFILE_INVALID"
    assert unknown.value.names == ("casino",)


@pytest.mark.spec("ARBORA-FLEET-R085.2")
def test_a_duplicate_role_or_port_and_a_malformed_entry_are_invalid(
    tmp_path: Path,
) -> None:
    fleet = _shipped()["fleet"]
    twin_role = {**fleet[1], "port": 40001}
    twin_port = {**fleet[2], "role": "x", "server": "fixture-x", "profile": "x"}
    twin_port["port"] = fleet[0]["port"]
    for bad, expected in (
        (twin_role, "role bank"),
        (twin_port, f"port {fleet[0]['port']}"),
    ):
        with pytest.raises(SandboxFleetRefused) as refused:
            load_sandbox_profile(_write(tmp_path, [*fleet, bad]))
        assert refused.value.code == "SANDBOX_FLEET_PROFILE_INVALID"
        assert expected in refused.value.names

    malformed: list[dict[str, Any]] = [
        {"role": "bank", "server": "bank", "profile": "bank", "port": 40000},
        {"role": "bank", "server": "fixture-bank", "profile": "other", "port": 40000},
        {"role": "bank", "server": "fixture-bank", "profile": "bank", "port": "40000"},
        {"role": "bank", "server": "fixture-bank", "profile": "bank", "port": 80},
        {"role": "bank", "server": "fixture-bank", "profile": "bank"},
        {
            "role": "bank",
            "server": "fixture-bank",
            "profile": "bank",
            "port": 40000,
            "token": "x",
        },
    ]
    for entry in malformed:
        with pytest.raises(SandboxFleetRefused) as refused:
            load_sandbox_profile(_write(tmp_path, [entry]))
        assert refused.value.code == "SANDBOX_FLEET_PROFILE_INVALID"
        assert refused.value.names == ("bank",)


@pytest.mark.spec("ARBORA-FLEET-R085.2")
def test_the_profile_names_data_only_and_needs_no_credential() -> None:
    text = PROFILE_PATH.read_text(encoding="utf-8").lower()
    for word in ("token", "secret", "password", "credential", "http"):
        assert word not in text
    assert set(_shipped()) == {"version", "fleet"}
    assert sandbox_fleet.PROFILE_VERSION == 2
