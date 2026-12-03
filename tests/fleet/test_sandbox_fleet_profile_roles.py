"""The sandbox fleet holds one fixture profile for each city role (ARBORA-FLEET-R085.2)."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tarfile
from pathlib import Path
from typing import Any

import pytest

from arbora.deployment.sandbox_fleet import (
    MANIFEST_PATH,
    MANIFEST_SOURCE_PATH,
    CoverageGap,
    SandboxFleetProfileInvalid,
    load_sandbox_profile,
    manifest_roles,
)


def _write(tmp_path: Path, entries: list[dict[str, Any]]) -> Path:
    target = tmp_path / "profile.json"
    target.write_text(json.dumps({"version": 2, "entries": entries}), encoding="utf-8")
    return target


def _shipped() -> list[dict[str, Any]]:
    return json.loads(Path(load_path()).read_text(encoding="utf-8"))["entries"]


def load_path() -> Path:
    from arbora.deployment.sandbox_fleet import PROFILE_PATH

    return PROFILE_PATH


@pytest.mark.spec("ARBORA-FLEET-R085.2")
def test_profile_has_one_entry_per_manifest_role_and_refuses_gaps(
    tmp_path: Path,
) -> None:
    roles = manifest_roles()
    profile = load_sandbox_profile()
    assert [e.role for e in profile.entries] == list(roles)
    assert all(
        e.server == f"fixture-{e.role}" and e.profile == e.role for e in profile.entries
    )
    assert profile.connectors == {e.server for e in profile.entries}
    assert len({e.port for e in profile.entries}) == len(roles)

    entries = _shipped()
    with pytest.raises(CoverageGap) as gap:
        load_sandbox_profile(_write(tmp_path, entries[2:]))
    assert gap.value.code == "COVERAGE_GAP"
    assert gap.value.roles == [entries[0]["role"], entries[1]["role"]]

    stranger = {
        **entries[0],
        "role": "not-a-role",
        "server": "fixture-not-a-role",
        "profile": "not-a-role",
    }
    duplicate_role = [*entries, dict(entries[0], port=entries[0]["port"] + 5000)]
    duplicate_port = [
        dict(entries[0]),
        dict(entries[1], port=entries[0]["port"]),
        *entries[2:],
    ]
    for bad, reason in (
        ([*entries, stranger], "not in the coverage manifest"),
        (duplicate_role, "duplicate role"),
        (duplicate_port, "duplicate port"),
        ([dict(entries[0], server="other"), *entries[1:]], "fixture-<role>"),
    ):
        with pytest.raises(SandboxFleetProfileInvalid) as refused:
            load_sandbox_profile(_write(tmp_path, bad))
        assert refused.value.code == "SANDBOX_FLEET_PROFILE_INVALID"
        assert reason in refused.value.reason


@pytest.mark.spec("ARBORA-FLEET-R085.2")
def test_vendored_manifest_matches_its_recorded_pin() -> None:
    source = json.loads(MANIFEST_SOURCE_PATH.read_text(encoding="utf-8"))
    assert source["package"] == "@knuckles-team/arbora-city"
    assert source["path"] == "mapping/coverage.json"
    digest = hashlib.sha256(MANIFEST_PATH.read_bytes()).hexdigest()
    assert digest == source["sha256"]


@pytest.mark.spec("ARBORA-FLEET-R085.2")
def test_vendored_manifest_is_byte_equal_to_the_pinned_package(tmp_path: Path) -> None:
    """Drift test: needs npm and the registry; it skips with the reason when it cannot run."""
    source = json.loads(MANIFEST_SOURCE_PATH.read_text(encoding="utf-8"))
    npm = shutil.which("npm")
    if npm is None:
        pytest.skip(
            "npm is not installed; the drift check against the package did not run"
        )
    spec = f"{source['package']}@{source['version']}"
    packed = subprocess.run(
        [npm, "pack", spec, "--silent", "--pack-destination", str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        cwd=tmp_path,
    )
    tarballs = sorted(tmp_path.glob("*.tgz"))
    if packed.returncode != 0 or not tarballs:
        pytest.skip(
            f"npm pack {spec} did not run (offline or unpublished): {packed.stderr.strip()[:200]}"
        )
    with tarfile.open(tarballs[0]) as archive:
        try:
            member = archive.extractfile("package/dist/mapping/coverage.json")
        except KeyError:
            pytest.skip(f"{spec} does not ship mapping/coverage.json yet")
        assert member is not None
        assert member.read() == MANIFEST_PATH.read_bytes()
