"""The city coverage manifest is bundled at build time and the sandbox reads the bundle (ARBORA-DEPLOY-R019.8).

The build fetches the arbora-city package at the pinned version, checks the archive and the
manifest against their digests and bundles the manifest; nothing generated is committed and a
pip-installed arbora never needs npm.
"""

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import sys
import tarfile
from pathlib import Path

import pytest

from arbora.deployment import sandbox
from arbora.identity.sandbox_principal import SandboxPrincipalRefusal

pytestmark = pytest.mark.spec("ARBORA-DEPLOY-R019.8")

REPO_ROOT = Path(__file__).resolve().parents[2]
PIN = REPO_ROOT / "arbora/deployment/city-coverage-pin.json"
MANIFEST = (REPO_ROOT / "tests/fleet/fixtures/city_coverage_manifest.json").read_bytes()
MEMBER = "package/dist/mapping/coverage.json"


def _script():
    spec = importlib.util.spec_from_file_location(
        "bundle_city_coverage", REPO_ROOT / "scripts" / "bundle_city_coverage.py"
    )
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _archive(content: bytes, member: str = MEMBER) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        info = tarfile.TarInfo(member)
        info.size = len(content)
        tar.addfile(info, io.BytesIO(content))
    return buffer.getvalue()


def _pin(tmp_path: Path, content: bytes) -> Path:
    pin = json.loads(PIN.read_text())
    pin["coverage_sha256"] = hashlib.sha256(content).hexdigest()
    path = tmp_path / "pin.json"
    path.write_text(json.dumps(pin))
    return path


def test_the_build_writes_the_manifest_of_a_package_that_matches_the_pin(tmp_path):
    out = tmp_path / "data" / "city-coverage.json"
    written = _script().bundle(
        pin_path=_pin(tmp_path, MANIFEST), out_path=out, archive=_archive(MANIFEST)
    )
    assert written == out and out.read_bytes() == MANIFEST


def test_a_manifest_that_is_not_the_pinned_one_fails_the_build_and_writes_nothing(
    tmp_path, capsys
):
    out = tmp_path / "city-coverage.json"
    with pytest.raises(SystemExit):
        _script().bundle(
            pin_path=_pin(tmp_path, MANIFEST),
            out_path=out,
            archive=_archive(MANIFEST + b" "),
        )
    assert "CITY_COVERAGE_INVALID" in capsys.readouterr().err and not out.exists()


def test_a_package_without_the_manifest_fails_the_build(tmp_path, capsys):
    with pytest.raises(SystemExit):
        _script().bundle(
            pin_path=_pin(tmp_path, MANIFEST),
            out_path=tmp_path / "x.json",
            archive=_archive(MANIFEST, "package/other.json"),
        )
    assert "CITY_COVERAGE_INVALID" in capsys.readouterr().err


def test_the_pin_names_a_digest_and_the_bundle_is_never_committed():
    pin = _script().load_pin(PIN)
    assert pin["version"] and len(pin["coverage_sha256"]) == 64
    assert "arbora/deployment/data/" in (REPO_ROOT / ".gitignore").read_text()


def test_the_sandbox_reads_the_bundled_manifest_and_refuses_typed_without_it(
    tmp_path, monkeypatch
):
    bundled = tmp_path / "city-coverage.json"
    bundled.write_bytes(MANIFEST)
    monkeypatch.setattr(sandbox, "bundled_city_coverage_path", lambda: bundled)
    assert sandbox._city_manifest() == json.loads(MANIFEST)
    bundled.unlink()
    with pytest.raises(SandboxPrincipalRefusal) as refused:
        sandbox._city_manifest()
    assert refused.value.code == "SANDBOX_FLEET_INCOMPLETE"
    assert "bundle_city_coverage" in str(refused.value)
