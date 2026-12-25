"""The arbora-city fleet profile holds one fixture profile per city role (ARBORA-FLEET-R085.2)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from arbora.deployment import arbora_city_fleet
from arbora.deployment.arbora_city_fleet import (
    PROFILE_PATH,
    ArboraCityFleetRefused,
    load_arbora_city_profile,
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
    path.write_text(
        json.dumps({"version": 4, "base": [], "fleet": fleet}), encoding="utf-8"
    )
    return path


@pytest.mark.spec("ARBORA-FLEET-R085.2")
def test_profile_has_one_entry_per_manifest_role_and_refuses_gaps(
    tmp_path: Path,
) -> None:
    manifest = _manifest()
    roles = [role["key"] for role in manifest["roles"]]
    profile = load_arbora_city_profile(manifest=manifest)

    assert [e.role for e in profile.entries] == roles
    assert len(roles) == 35
    for entry in profile.entries:
        assert entry.server == f"fixture-{entry.role}"
        assert entry.profile == entry.role
    assert profile.connectors == {f"fixture-{role}" for role in roles}

    fleet = _shipped()["fleet"]
    # A manifest role without an entry is a COVERAGE_GAP naming each missing role.
    with pytest.raises(ArboraCityFleetRefused) as gap:
        load_arbora_city_profile(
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
    }
    with pytest.raises(ArboraCityFleetRefused) as unknown:
        load_arbora_city_profile(_write(tmp_path, [*fleet, stray]), manifest)
    assert unknown.value.code == "ARBORA_CITY_FLEET_PROFILE_INVALID"
    assert unknown.value.names == ("casino",)


@pytest.mark.spec("ARBORA-FLEET-R085.2")
def test_the_file_names_no_port_and_each_start_gives_one() -> None:
    profile = load_arbora_city_profile(manifest=_manifest())
    assert {e.port for e in profile.entries} == {0}  # the file names no port
    ports = list(range(40000, 40035))
    assert [e.port for e in arbora_city_fleet.on_ports(profile, ports).entries] == ports


@pytest.mark.spec("ARBORA-FLEET-R085.2")
def test_a_duplicate_role_and_a_malformed_entry_are_invalid(
    tmp_path: Path,
) -> None:
    fleet = _shipped()["fleet"]
    with pytest.raises(ArboraCityFleetRefused) as refused:
        load_arbora_city_profile(_write(tmp_path, [*fleet, fleet[1]]))
    assert refused.value.code == "ARBORA_CITY_FLEET_PROFILE_INVALID"
    assert refused.value.names == ("role bank",)

    malformed: list[dict[str, Any]] = [
        {"role": "bank", "server": "bank", "profile": "bank"},
        {"role": "bank", "server": "fixture-bank", "profile": "other"},
        {"role": "bank", "server": "fixture-bank"},
        # A port is chosen when arbora-city starts, never in the file.
        {"role": "bank", "server": "fixture-bank", "profile": "bank", "port": 40000},
        {
            "role": "bank",
            "server": "fixture-bank",
            "profile": "bank",
            "token": "x",
        },
    ]
    for entry in malformed:
        with pytest.raises(ArboraCityFleetRefused) as refused:
            load_arbora_city_profile(_write(tmp_path, [entry]))
        assert refused.value.code == "ARBORA_CITY_FLEET_PROFILE_INVALID"
        assert refused.value.names == ("bank",)


@pytest.mark.spec("ARBORA-FLEET-R085.2")
def test_the_profile_names_data_only_and_needs_no_credential() -> None:
    text = PROFILE_PATH.read_text(encoding="utf-8").lower()
    for word in ("token", "secret", "password", "credential", "http"):
        assert word not in text
    assert set(_shipped()) == {"version", "base", "fleet"}
    assert arbora_city_fleet.PROFILE_VERSION == 4
