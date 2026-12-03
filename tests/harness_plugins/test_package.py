"""One npm package per harness, built from the local-door bundle (ARBORA-HARNESS-PLUGINS-R018.1)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from arbora.harness_plugins import cli
from arbora.version import __version__
from tests.harness_plugins.conftest import write_registry


def _files(root: Path) -> list[str]:
    return sorted(
        p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()
    )


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.1")
@pytest.mark.parametrize(
    ("harness", "name"),
    [
        ("claude-code", "@knuckles-team/arbora-plugin-claude-code"),
        ("opencode", "@knuckles-team/arbora-plugin-opencode"),
    ],
)
def test_package_holds_the_tree_version_and_digest_only(
    harness: str,
    name: str,
    home: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write_registry(home)
    # A configured remote door never reaches a published package.
    monkeypatch.setenv("ARBORA_PUBLIC_URL", "https://door.example.test")
    out = tmp_path / "package"
    assert cli.main(["package", "--harness", harness, "--out", str(out)]) == 0
    answer = json.loads(capsys.readouterr().out)
    package = json.loads((out / "package.json").read_text())
    assert package["name"] == name == answer["package"]
    assert package["version"] == __version__ == answer["version"]
    assert package["arbora"]["bundleDigest"] == answer["digest"]
    assert package["publishConfig"] == {"access": "public", "provenance": True}
    assert package["private"] is False

    monkeypatch.delenv("ARBORA_PUBLIC_URL")
    tree = tmp_path / "tree"
    assert (
        cli.main(["bundle", "--harness", harness, "--out", str(tree), "--print-path"])
        == 0
    )
    capsys.readouterr()
    # The package is the no-endpoint tree plus its package metadata, nothing else.
    metadata = {"package.json", "package-lock.json"}
    assert set(_files(out)) == set(_files(tree)) | metadata
    lock = json.loads((out / "package-lock.json").read_text())
    assert lock["packages"][""] == {"name": name, "version": __version__}
    assert package["files"] == sorted(
        p.name for p in out.iterdir() if p.name not in metadata
    )
    data = [p for p in out.rglob("*") if p.is_file() and p.suffix in {".json", ".md"}]
    text = "".join(p.read_text() for p in data)
    assert "door.example.test" not in text and "oauth" not in text.lower()
    if harness == "opencode":
        assert "door.example.test" not in (out / "server.ts").read_text()
    assert '"command": "arbora"' in text or '"command": [' in text


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.1")
def test_package_refuses_an_unpublished_harness_and_an_invalid_bundle(
    home: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    out = tmp_path / "package"
    assert cli.main(["package", "--harness", "codex", "--out", str(out)]) == 2
    assert "PACKAGE_HARNESS_UNSUPPORTED" in capsys.readouterr().err
    monkeypatch.setattr(
        "arbora.harness_plugins.validate.validate_tree", lambda *_: ["no skills"]
    )
    assert cli.main(["package", "--harness", "claude-code", "--out", str(out)]) == 2
    assert "BUNDLE_INVALID" in capsys.readouterr().err
    assert not out.exists()
