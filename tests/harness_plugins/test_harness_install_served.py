"""Install proof and the door by URL (ARBORA-HARNESS-PLUGINS-R018.3, R020.2).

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
import secrets
import shutil
import signal
import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from arbora.harness_plugins.cli import package_name
from arbora.version import __version__
from tests.harness_plugins.conftest import CONSOLE, console_env

# A bound on each harness command, so a wedged CLI fails the test instead of hanging it.
COMMAND_TIMEOUT_S = 300

# The grace a spawned harness server gets to exit on a stop signal before its PID takes SIGKILL.
SERVE_STOP_GRACE_S = 30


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
        [*CONSOLE, "plugin", "package", "--harness", harness, "--out", str(out)],
        console_env(_clean_env(home, ARBORA_PLUGIN_FILE_STORE="1")),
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


@pytest.fixture
def door_url() -> Iterator[str]:
    """A door over streamable HTTP on loopback: arbora's intent surface, no sign-in."""
    import uvicorn

    from tests.mcp_server._stdio_surface import build

    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(build().http_app(), log_level="critical", lifespan="on")
        )
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [listener]}, daemon=True
        )
        thread.start()
        try:
            _wait(lambda: server.started, "the loopback door")
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(COMMAND_TIMEOUT_S)


def _wait(ready: Any, what: str) -> None:
    deadline = time.monotonic() + COMMAND_TIMEOUT_S
    while not ready():
        assert time.monotonic() < deadline, f"timed out waiting for {what}"
        time.sleep(0.25)


def _stop_serve(serve: subprocess.Popen[bytes]) -> None:
    """Stop the harness server by its PID: a stop signal, SIGKILL when ignored, and the proof it is gone."""
    serve.terminate()
    try:
        serve.wait(SERVE_STOP_GRACE_S)
    except subprocess.TimeoutExpired:
        os.kill(serve.pid, signal.SIGKILL)
        serve.wait(SERVE_STOP_GRACE_S)
    assert serve.poll() is not None, f"harness server pid {serve.pid} survived the stop"


def _installed(root: Path, manifest: dict[str, Any]) -> list[dict[str, Any]]:
    found = []
    for path in root.rglob("package.json"):
        held = json.loads(path.read_text())
        if held.get("name") == manifest["name"]:
            found.append(held)
    return found


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.3", "ARBORA-HARNESS-PLUGINS-R020.2")
def test_claude_code_installs_the_package_and_reaches_the_door_by_url(
    claude_code_package: tuple[Registry, dict[str, Any]],
    door_url: str,
    tmp_path: Path,
) -> None:
    registry, manifest = claude_code_package
    home = tmp_path / "claude-home"
    config = home / ".claude"
    work = tmp_path / "work"
    work.mkdir()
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
        home,
        CLAUDE_CONFIG_DIR=str(config),
        npm_config_registry=registry.url,
        ARBORA_DOOR_URL=door_url,
    )
    _run(["claude", "plugin", "marketplace", "add", str(market)], env, work)
    _run(["claude", "plugin", "install", "arbora@arbora-local"], env, work)
    # The package came from the registry, by name, then as its tarball.
    assert any(path.endswith(".tgz") for path in registry.requests)
    (installed,) = {
        held["arbora"]["bundleDigest"] for held in _installed(config, manifest)
    }
    assert installed == manifest["arbora"]["bundleDigest"]
    # The harness checks a server's health only in a folder the user trusts.
    state = config / ".claude.json"
    trusted = json.loads(state.read_text())
    trusted.setdefault("projects", {})[str(work)] = {"hasTrustDialogAccepted": True}
    state.write_text(json.dumps(trusted))
    listing = _run(["claude", "mcp", "list"], env, work)
    door = [line for line in listing.splitlines() if line.startswith("plugin:arbora:")]
    assert len(door) == 1, listing
    # The URL setting named the door; the harness reached it over HTTP.
    assert f"{door_url}/mcp (HTTP)" in door[0]
    assert "Connected" in door[0], door[0]


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.3", "ARBORA-HARNESS-PLUGINS-R020.2")
def test_opencode_installs_the_package_and_reaches_the_door_by_url(
    opencode_package: tuple[Registry, dict[str, Any]],
    door_url: str,
    tmp_path: Path,
) -> None:
    registry, manifest = opencode_package
    home = tmp_path / "opencode-home"
    work = tmp_path / "work"
    work.mkdir()
    password = secrets.token_urlsafe(24)
    env = _clean_env(
        home,
        NPM_CONFIG_REGISTRY=registry.url,
        ARBORA_DOOR_URL=door_url,
        OPENCODE_PASSWORD=password,
    )
    spec = f"{manifest['name']}@{manifest['version']}"
    _run(["opencode", "plugin", "add", spec], env, work)
    assert any(path.endswith(".tgz") for path in registry.requests)
    config = json.loads((home / ".config/opencode/opencode.json").read_text())
    assert spec in config["plugins"]
    (installed,) = _installed(home / ".cache/opencode", manifest)
    assert installed["arbora"]["bundleDigest"] == manifest["arbora"]["bundleDigest"]
    assert installed["main"] == "server.ts"
    # A private server of this home loads the plugin; its MCP list names the door.
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server_url = f"http://127.0.0.1:{port}"
    serve = subprocess.Popen(
        ["opencode", "serve", "--hostname", "127.0.0.1", "--port", str(port)],
        env=env,
        cwd=work,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    door: dict[str, Any] = {}

    def door_listed() -> bool:
        done = subprocess.run(
            ["opencode", "api", "GET", "/api/mcp", "--server", server_url],
            capture_output=True,
            text=True,
            env=env,
            cwd=work,
            timeout=COMMAND_TIMEOUT_S,
            check=False,
        )
        if done.returncode != 0:
            return False
        for server in json.loads(done.stdout).get("data", []):
            if server.get("name") == "arbora":
                door.update(server)
                return server.get("status", {}).get("status") == "connected"
        return False

    try:
        _wait(door_listed, "opencode to connect the arbora door")
    finally:
        _stop_serve(serve)
    assert door["status"] == {"status": "connected"}
