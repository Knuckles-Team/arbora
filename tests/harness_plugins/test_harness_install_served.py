"""Install proof: each harness installs the published package (ARBORA-HARNESS-PLUGINS-R018.3).

The package of R018.1 is packed with npm and served from a loopback npm
registry, so the harness installs it exactly as it installs the published
package: by name and version from a registry. Each harness runs in a clean
home. A harness CLI that is absent skips its test with the reason stated.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from arbora.harness_plugins.cli import package_name
from arbora.version import __version__

# A bound on each harness command, so a wedged CLI fails the test instead of hanging it.
COMMAND_TIMEOUT_S = 300


def _clean_env(home: Path, **extra: str) -> dict[str, str]:
    """A child environment with a clean home and nothing else of this process's identity."""
    return {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "XDG_CACHE_HOME": str(home / ".cache"),
        "XDG_DATA_HOME": str(home / ".local/share"),
        "XDG_STATE_HOME": str(home / ".local/state"),
        **extra,
    }


def _run(argv: list[str], env: dict[str, str], cwd: Path) -> str:
    done = subprocess.run(
        argv,
        capture_output=True,
        text=True,
        env=env,
        cwd=cwd,
        timeout=COMMAND_TIMEOUT_S,
        check=False,
    )
    assert done.returncode == 0, (argv, done.stdout[-2000:], done.stderr[-2000:])
    return done.stdout


def _require(*commands: str) -> None:
    for command in commands:
        if shutil.which(command) is None:
            pytest.skip(f"the {command} CLI is not installed on this host")


def _pack(harness: str, tmp_path: Path) -> tuple[Path, dict[str, Any]]:
    """Build the package with R018.1 and pack it as npm would publish it."""
    home = tmp_path / "build-home"
    home.mkdir()
    out = tmp_path / "package" / harness
    _run(
        [
            sys.executable,
            "-c",
            "import sys; from arbora.console import main; sys.argv[0] = 'arbora'; main()",
            "plugin",
            "package",
            "--harness",
            harness,
            "--out",
            str(out),
        ],
        _clean_env(home, ARBORA_PLUGIN_FILE_STORE="1"),
        tmp_path,
    )
    manifest = json.loads((out / "package.json").read_text())
    dest = tmp_path / "packed"
    dest.mkdir(exist_ok=True)
    packed = json.loads(
        _run(
            ["npm", "pack", "--json", "--pack-destination", str(dest)],
            _clean_env(home),
            out,
        )
    )
    return dest / packed[0]["filename"], manifest


class Registry:
    """A loopback npm registry that serves one package version."""

    def __init__(self, tarball: Path, name: str, version: str) -> None:
        data = tarball.read_bytes()
        self.requests: list[str] = []
        requests = self.requests
        registry = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                requests.append(self.path)
                base = registry.url
                if self.path.endswith(".tgz"):
                    body = data
                else:
                    integrity = base64.b64encode(hashlib.sha512(data).digest())
                    body = json.dumps(
                        {
                            "name": name,
                            "dist-tags": {"latest": version},
                            "versions": {
                                version: {
                                    "name": name,
                                    "version": version,
                                    "dist": {
                                        "tarball": f"{base}/package.tgz",
                                        "integrity": "sha512-" + integrity.decode(),
                                    },
                                }
                            },
                        }
                    ).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: Any) -> None:
                return

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


def _served(harness: str, tmp_path: Path) -> Iterator[tuple[Registry, dict[str, Any]]]:
    tarball, manifest = _pack(harness, tmp_path)
    assert manifest["name"] == package_name(harness)
    assert manifest["version"] == __version__
    registry = Registry(tarball, manifest["name"], manifest["version"])
    try:
        yield registry, manifest
    finally:
        registry.close()


@pytest.fixture
def claude_code_package(tmp_path: Path) -> Iterator[tuple[Registry, dict[str, Any]]]:
    _require("claude", "npm")
    yield from _served("claude-code", tmp_path)


@pytest.fixture
def opencode_package(tmp_path: Path) -> Iterator[tuple[Registry, dict[str, Any]]]:
    _require("opencode", "npm")
    yield from _served("opencode", tmp_path)


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.3")
def test_claude_code_installs_the_package_and_registers_the_door(
    claude_code_package: tuple[Registry, dict[str, Any]], tmp_path: Path
) -> None:
    registry, manifest = claude_code_package
    home = tmp_path / "claude-home"
    market = tmp_path / "marketplace"
    (market / ".claude-plugin").mkdir(parents=True)
    (market / ".claude-plugin/marketplace.json").write_text(
        json.dumps(
            {
                "name": "arbora-local",
                "owner": {"name": "arbora"},
                "plugins": [
                    {
                        "name": "arbora",
                        "source": {
                            "source": "npm",
                            "package": manifest["name"],
                            "version": manifest["version"],
                            "registry": registry.url,
                        },
                    }
                ],
            }
        )
    )
    env = _clean_env(
        home, CLAUDE_CONFIG_DIR=str(home / ".claude"), npm_config_registry=registry.url
    )
    _run(["claude", "plugin", "marketplace", "add", str(market)], env, tmp_path)
    _run(["claude", "plugin", "install", "arbora@arbora-local"], env, tmp_path)
    # The package came from the registry, by name, then as its tarball.
    assert any(path.endswith(".tgz") for path in registry.requests)
    # The harness names the package's one door entry: the local stdio door.
    listing = _run(["claude", "mcp", "list"], env, tmp_path)
    door = [line for line in listing.splitlines() if line.startswith("plugin:arbora:")]
    assert len(door) == 1, listing
    assert "arbora --transport stdio" in door[0]
    installed = [
        json.loads(path.read_text())
        for path in (home / ".claude").rglob("package.json")
        if json.loads(path.read_text()).get("name") == manifest["name"]
    ]
    assert installed and all(
        found["arbora"]["bundleDigest"] == manifest["arbora"]["bundleDigest"]
        for found in installed
    )


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.3")
def test_opencode_installs_the_package_into_its_plugin_list(
    opencode_package: tuple[Registry, dict[str, Any]], tmp_path: Path
) -> None:
    registry, manifest = opencode_package
    home = tmp_path / "opencode-home"
    work = tmp_path / "work"
    work.mkdir()
    env = _clean_env(home, NPM_CONFIG_REGISTRY=registry.url)
    spec = f"{manifest['name']}@{manifest['version']}"
    _run(["opencode", "plugin", "add", spec], env, work)
    assert any(path.endswith(".tgz") for path in registry.requests)
    config = json.loads((home / ".config/opencode/opencode.json").read_text())
    assert spec in config["plugins"]
    installed = [
        json.loads(path.read_text())
        for path in (home / ".cache/opencode").rglob("package.json")
        if json.loads(path.read_text()).get("name") == manifest["name"]
    ]
    assert len(installed) == 1
    assert installed[0]["arbora"]["bundleDigest"] == manifest["arbora"]["bundleDigest"]
    assert installed[0]["main"] == "server.ts"
