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
    harness: str, home: Path, tmp_path: Path
) -> None:
    out = tmp_path / "pkg"
    assert cli.main(["package", "--harness", harness, "--out", str(out)]) == 0
    manifest = json.loads((out / "package.json").read_text())
    assert manifest["name"] == f"@knuckles-team/arbora-plugin-{harness}"
    assert manifest["version"] == __version__
    digest = manifest["arbora"]["bundleDigest"]
    assert len(digest) == 64
    # Beside the rendered tree: the manifest, the README and the lockfile only.
    held = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert {"package.json", "README.md", "package-lock.json"} <= held
    top = {name.split("/")[0] for name in held}
    assert top <= {
        "package.json",
        "README.md",
        "package-lock.json",
        "connectors.md",
        ".mcp.json",
        "bundle.json",
        "server.ts",
        "skills",
        "commands",
        "hooks",
        ".claude-plugin",
    }, top
    # A second build of the same inputs is the same tree.
    again = tmp_path / "again"
    assert cli.main(["package", "--harness", harness, "--out", str(again)]) == 0
    assert json.loads((again / "package.json").read_text()) == manifest
    # The door is the URL setting of R020.1, never a URL.
    text = json.dumps(
        [
            (p.name, p.read_text())
            for p in out.rglob("*.json")
            if p.name not in {"package.json", "package-lock.json"}
        ]
    )
    assert "${ARBORA_DOOR_URL}/mcp" in text
    assert "://" not in text.replace("https://github.com", "").replace(
        "http://127.0.0.1:19876/mcp/oauth/callback", ""
    )


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.1")
def test_package_refuses_a_harness_with_no_package(home: Path, tmp_path: Path) -> None:
    assert (
        cli.main(["package", "--harness", "codex", "--out", str(tmp_path / "x")]) == 2
    )


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.1")
def test_package_carries_a_dependency_free_lockfile(home: Path, tmp_path: Path) -> None:
    out = tmp_path / "pkg"
    assert cli.main(["package", "--harness", "opencode", "--out", str(out)]) == 0
    manifest = json.loads((out / "package.json").read_text())
    lock = json.loads((out / "package-lock.json").read_text())
    # The frozen install of the npm workflow needs it; it names no dependency.
    assert lock["lockfileVersion"] == 3
    assert (lock["name"], lock["version"]) == (manifest["name"], manifest["version"])
    assert set(lock["packages"]) == {""}
    assert "dependencies" not in lock["packages"][""]


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.1")
def test_package_lands_across_filesystems(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import errno
    import os

    real_rename = os.rename

    def cross_device(src: str | os.PathLike[str], dst: str | os.PathLike[str]) -> None:
        if "arbora-plugin-" in os.fspath(src):
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        real_rename(src, dst)

    # The staging directory and the target sit on different filesystems.
    monkeypatch.setattr(os, "rename", cross_device)
    out = tmp_path / "pkg"
    assert cli.main(["package", "--harness", "claude-code", "--out", str(out)]) == 0
    assert (out / ".claude-plugin/plugin.json").is_file()
    assert (out / "package.json").is_file()


#: Every setting the local engine and the stdio door need (R020.3).
LOCAL_SETTINGS = (
    "GRAPH_SERVICE_AUTH_SECRET",
    "MEDULLA_AUDIENCE",
    "MEDULLA_TENANT",
    "MEDULLA_POLICY_VERSION",
    "MEDULLA_SIGNER_KEYS_JSON",
    "MEDULLA_REQUIRE_OIDC",
    "KG_POLICY_VERSION",
    "KG_AUTH_TOKEN_REF",
    "AUTH_JWT_JWKS_URI",
    "AUTH_JWT_ISSUER",
    "AUTH_JWT_AUDIENCE",
)


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R020.3")
@pytest.mark.parametrize("harness", ["claude-code", "opencode"])
def test_package_readme_names_the_door_setting_and_every_local_setting(
    harness: str, home: Path, tmp_path: Path
) -> None:
    out = tmp_path / "pkg"
    assert cli.main(["package", "--harness", harness, "--out", str(out)]) == 0
    readme = (out / "README.md").read_text()
    name = f"@knuckles-team/arbora-plugin-{harness}"
    assert readme.startswith(f"# {name}\n")
    # The deployed door comes first, then the local door.
    door, local = readme.split("## Run a local door over stdio")
    assert "`ARBORA_DOOR_URL`" in door and "arbora-native-mcp" in door
    assert name in door and "{" + "package}" not in readme
    assert f"arbora plugin install --harness {harness}" in local
    missing = [setting for setting in LOCAL_SETTINGS if f"`{setting}`" not in local]
    assert missing == []
