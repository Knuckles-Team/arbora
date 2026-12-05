"""``arbora plugin package`` (ARBORA-HARNESS-PLUGINS-R018.1)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from arbora.harness_plugins import cli
from arbora.version import __version__


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.1")
@pytest.mark.parametrize("harness", ["claude-code", "opencode"])
def test_package_holds_the_tree_version_and_digest_only(
    harness: str, home: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "pkg"
    assert cli.main(["package", "--harness", harness, "--out", str(out)]) == 0
    manifest = json.loads((out / "package.json").read_text())
    assert manifest["name"] == f"@knuckles-team/arbora-plugin-{harness}"
    assert manifest["version"] == __version__
    digest = manifest["arbora"]["bundleDigest"]
    assert len(digest) == 64
    # The same tree built for a bundle has the same digest and the same files.
    bundle = tmp_path / "bundle"
    assert cli.main(["bundle", "--harness", harness, "--out", str(bundle)]) == 0
    assert digest in capsys.readouterr().out
    held = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    tree = {p.relative_to(bundle).as_posix() for p in bundle.rglob("*") if p.is_file()}
    assert held - tree <= {"package.json"}
    assert tree <= held
    # No endpoint is rendered: the local door only.
    assert "http" not in json.dumps(
        [
            (p.name, p.read_text())
            for p in out.rglob("*.json")
            if p.name != "package.json"
        ]
    ).replace("https://github.com", "")


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.1")
def test_package_refuses_a_harness_with_no_package(home: Path, tmp_path: Path) -> None:
    assert (
        cli.main(["package", "--harness", "codex", "--out", str(tmp_path / "x")]) == 2
    )
