"""Install proofs through the real harness command lines (ARBORA-HARNESS-PLUGINS-R018.3).

Each test builds the package with the R018.1 builder, serves its tarball from
a loopback npm registry that is the harness's only registry, installs it into
a clean harness home with the harness's own commands, and runs the harness
headless with one prompt that calls ``find``: the run must list the door
tools. A missing harness command line is a skip with its stated reason; no
other skip exists in this module.
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
from collections.abc import Iterator
from pathlib import Path

import pytest

from arbora.version import __version__
from tests.harness_plugins.conftest import write_skill

DOOR_TOOLS = ("find", "ask", "write", "act", "manage", "why")
#: The one prompt the harness runs headless: it calls ``find`` and names the
#: door tools the run lists.
FIND_PROMPT = (
    "Call the find tool with action='describe' and report what it lists. "
    "Then name every MCP tool the arbora door provides."
)
CONNECT_SECONDS = 180


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _environment(root: Path, registry: str) -> dict[str, str]:
    """A clean home for the harness and the door it starts, with one default registry."""
    env = {
        "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
        "LANG": "C.UTF-8",
        "HOME": str(root),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_DATA_HOME": str(root / "data"),
        "XDG_STATE_HOME": str(root / "state"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "XDG_RUNTIME_DIR": str(root / "run"),
        "ENGINE_LOCAL_PORT": str(_free_port()),
        "npm_config_registry": registry,
        "BUN_CONFIG_REGISTRY": registry,
        "MCP_TIMEOUT": str(CONNECT_SECONDS * 1000),
        # The explicit tokenless local mode: the installed door entry names its
        # harness, and a named harness with no stored sign-in refuses in the
        # external mode (R016.3). The anonymous mode is the one-machine door
        # mode of the specification (ARBORA-IDENTITY-R004).
        "ARBORA_AUTH_MODE": "none",
    }
    (root / "run").mkdir(parents=True, exist_ok=True)
    (root / "run").chmod(0o700)
    return env


def _run(
    argv: list[str], env: dict[str, str], cwd: Path, seconds: int = 300
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        capture_output=True,
        text=True,
        env=env,
        cwd=cwd,
        timeout=seconds,
        check=False,
    )


def _package_tarball(root: Path, harness: str) -> tuple[Path, str, str]:
    """The packed tarball of the package the console builds for ``harness``."""
    skills = root / "skills"
    for name in ("canopy", "session-handoff"):
        write_skill(skills, name)
    built = _run(
        [
            "arbora",
            "plugin",
            "package",
            "--harness",
            harness,
            "--out",
            str(root / f"package-{harness}"),
            "--skills-root",
            str(skills),
        ],
        {
            "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
            "LANG": "C.UTF-8",
            "HOME": str(root),
            "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_DATA_HOME": str(root / "data"),
            "ARBORA_PLUGIN_FILE_STORE": "1",
        },
        root,
    )
    assert built.returncode == 0, built.stderr
    report = json.loads(built.stdout)
    packed = _run(
        ["npm", "pack", report["path"], "--silent", "--pack-destination", str(root)],
        dict(os.environ),
        root,
    )
    assert packed.returncode == 0, packed.stderr
    return (
        root / packed.stdout.strip().splitlines()[-1],
        report["package"],
        __version__,
    )


class _Registry(http.server.BaseHTTPRequestHandler):
    """A loopback npm registry that serves one package and its tarball."""

    document: bytes = b""
    tarball: bytes = b""

    def do_GET(self) -> None:  # noqa: N802 - the handler protocol
        tarball = self.path.endswith(".tgz")
        body = self.tarball if tarball else self.document
        self.send_response(200)
        self.send_header(
            "Content-Type",
            "application/octet-stream" if tarball else "application/json",
        )
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        return


@pytest.fixture
def registry() -> Iterator[object]:
    """Start loopback registries on demand: ``serve(tarball, name, version)`` returns its URL."""
    servers: list[http.server.HTTPServer] = []

    def serve(tarball: Path, name: str, version: str) -> str:
        data = tarball.read_bytes()
        port = _free_port()
        url = f"http://127.0.0.1:{port}"
        handler = type(
            "Handler",
            (_Registry,),
            {
                "tarball": data,
                "document": json.dumps(
                    {
                        "name": name,
                        "dist-tags": {"latest": version},
                        "versions": {
                            version: {
                                "name": name,
                                "version": version,
                                "dist": {
                                    "tarball": f"{url}/package.tgz",
                                    "integrity": "sha512-"
                                    + base64.b64encode(
                                        hashlib.sha512(data).digest()
                                    ).decode(),
                                    "shasum": hashlib.sha1(data).hexdigest(),  # noqa: S324
                                },
                            }
                        },
                    }
                ).encode(),
            },
        )
        server = http.server.HTTPServer(("127.0.0.1", port), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return url

    yield serve
    for server in servers:
        server.shutdown()
        server.server_close()


def _require(command: str) -> None:
    if shutil.which(command) is None:
        pytest.skip(f"the {command} command line is not installed on this host")


def _assert_lists_the_door_tools(run: subprocess.CompletedProcess[str]) -> None:
    """The headless run must list the door tools."""
    assert run.returncode == 0, run.stdout + run.stderr
    for tool in DOOR_TOOLS:
        assert tool in run.stdout, run.stdout + run.stderr


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.3")
@pytest.mark.timeout(600)
def test_claude_code_installs_the_package_and_calls_find(
    registry: object,
) -> None:
    _require("claude")
    _require("npm")
    root = Path(tempfile.mkdtemp(prefix="claude-install-"))
    tarball, name, version = _package_tarball(root, "claude-code")
    with tarfile.open(tarball) as archive:
        assert "package/.mcp.json" in archive.getnames()
    url = registry(tarball, name, version)  # type: ignore[operator]
    env = {**_environment(root, url), "CLAUDE_CONFIG_DIR": str(root / "claude")}
    marketplace = root / "marketplace"
    (marketplace / ".claude-plugin").mkdir(parents=True)
    (marketplace / ".claude-plugin" / "marketplace.json").write_text(
        json.dumps(
            {
                "name": "arbora-local",
                "owner": {"name": "arbora"},
                "plugins": [
                    {
                        "name": "arbora",
                        "description": "The arbora door.",
                        "source": {
                            "source": "npm",
                            "package": name,
                            "version": version,
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    added = _run(
        ["claude", "plugin", "marketplace", "add", str(marketplace)], env, root
    )
    assert added.returncode == 0, added.stdout + added.stderr
    installed = _run(["claude", "plugin", "install", "arbora@arbora-local"], env, root)
    assert installed.returncode == 0, installed.stdout + installed.stderr

    # The harness runs headless with the one prompt that calls ``find``; the
    # run lists the door tools.
    run = _run(["claude", "-p", FIND_PROMPT], env, root, seconds=CONNECT_SECONDS + 60)
    _assert_lists_the_door_tools(run)


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R018.3")
@pytest.mark.timeout(600)
def test_opencode_installs_the_package_and_calls_find(
    registry: object,
) -> None:
    _require("opencode")
    _require("npm")
    root = Path(tempfile.mkdtemp(prefix="opencode-install-"))
    tarball, name, version = _package_tarball(root, "opencode")
    with tarfile.open(tarball) as archive:
        assert "package/bundle.json" in archive.getnames()
    url = registry(tarball, name, version)  # type: ignore[operator]
    env = _environment(root, url)
    port = str(_free_port())
    # The harness runs one background service per user on a fixed port; the
    # clean home gets its own so a developer's running service is never touched.
    assert _run(["opencode", "service", "set", "port", port], env, root).returncode == 0
    try:
        added = _run(["opencode", "plugin", "add", name], env, root)
        assert added.returncode == 0, added.stdout + added.stderr
        config = json.loads(
            (root / "config" / "opencode" / "opencode.json").read_text(encoding="utf-8")
        )
        assert config["plugins"] == [name]

        # The harness runs headless with the one prompt that calls ``find``;
        # the run lists the door tools.
        run = _run(
            ["opencode", "run", FIND_PROMPT], env, root, seconds=CONNECT_SECONDS + 60
        )
        _assert_lists_the_door_tools(run)
    finally:
        _run(["opencode", "service", "stop"], env, root, seconds=60)
