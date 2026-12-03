"""Hot-path proofs of the packaged local door (R016.3, R016.7, R016.8).

Each test starts the real console script from a bundle entry in an isolated home
and talks to it as a harness does: over stdio for the local door, over streamable
HTTP for a bundle built with an endpoint. Nothing here stands in for the engine.
"""

from __future__ import annotations

import asyncio
import functools
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastmcp import Client
from fastmcp.client.transports import StdioTransport

from tests.harness_plugins.conftest import write_skill

pytestmark = pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason="the socket proofs read /proc; the local door itself is platform independent",
)

BANNER = "Arbora is running in unsecured loopback mode."
LOOPBACK_HEX = "0100007F"


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _environment(root: Path, engine_port: int) -> dict[str, str]:
    """An environment holding nothing configured: no endpoint, auth mode or secret."""
    env = {
        "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
        "LANG": "C.UTF-8",
        "HOME": str(root),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_DATA_HOME": str(root / "data"),
        "XDG_STATE_HOME": str(root / "state"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "XDG_RUNTIME_DIR": str(root / "run"),
        "ENGINE_LOCAL_PORT": str(engine_port),
    }
    (root / "run").mkdir(parents=True, exist_ok=True)
    (root / "run").chmod(0o700)
    return env


def _bundle_entry(root: Path, env: dict[str, str], *flags: str) -> dict[str, Any]:
    """The one MCP entry of the claude-code bundle the console builds."""
    skills = root / "skills"
    for name in ("canopy", "session-handoff"):
        write_skill(skills, name)
    done = subprocess.run(
        [
            "arbora",
            "plugin",
            "bundle",
            "--harness",
            "claude-code",
            "--skills-root",
            str(skills),
            "--print-path",
            *flags,
        ],
        capture_output=True,
        text=True,
        env={**env, "ARBORA_PLUGIN_FILE_STORE": "1"},
        timeout=120,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    servers = json.loads((Path(done.stdout.strip()) / ".mcp.json").read_text())
    (entry,) = servers["mcpServers"].values()
    return dict(entry)


def _descendants(root_pid: int) -> list[tuple[int, list[str]]]:
    """Every process below ``root_pid`` (the engine detaches into its own session)."""
    parents: dict[int, int] = {}
    commands: dict[int, list[str]] = {}
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            stat = (entry / "stat").read_text()
            commands[int(entry.name)] = (
                (entry / "cmdline").read_bytes().decode().split("\0")
            )
        except OSError:
            continue
        parents[int(entry.name)] = int(stat.rsplit(")", 1)[1].split()[1])
    return [(pid, commands[pid]) for pid in commands if _below(pid, root_pid, parents)]


def _below(pid: int, root_pid: int, parents: dict[int, int]) -> bool:
    while pid in parents and pid != root_pid:
        pid = parents[pid]
    return pid == root_pid


def _find(argv_part: str, *, exclude: str = "") -> list[int]:
    """Pids whose command line holds ``argv_part``."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit():
            continue
        try:
            command = (entry / "cmdline").read_bytes().decode().replace("\0", " ")
        except OSError:
            continue
        if argv_part in command and (not exclude or exclude not in command):
            found.append(int(entry.name))
    return found


def _listeners(pid: int) -> set[tuple[str, int]]:
    """The ``(address hex, port)`` pairs ``pid`` listens on over TCP."""
    inodes = set()
    for fd in (Path("/proc") / str(pid) / "fd").iterdir():
        try:
            target = os.readlink(fd)
        except OSError:
            continue
        if target.startswith("socket:["):
            inodes.add(target[8:-1])
    listening = set()
    for table in ("tcp", "tcp6"):
        lines = (Path("/proc") / str(pid) / "net" / table).read_text().splitlines()[1:]
        for line in lines:
            fields = line.split()
            if fields[3] == "0A" and fields[9] in inodes:
                address, port = fields[1].rsplit(":", 1)
                listening.add(
                    (address[-8:] if table == "tcp" else address, int(port, 16))
                )
    return listening


def _stop(pids: list[int]) -> None:
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            continue


async def _stdio_session(
    entry: dict[str, Any], env: dict[str, str], port: int
) -> dict[str, Any]:
    """Boot the entry over stdio and collect what a harness sees."""
    transport = StdioTransport(
        command=entry["command"], args=entry["args"], env=env, keep_alive=False
    )
    async with Client(transport, timeout=240) as client:
        tools = [tool.name for tool in await client.list_tools()]
        listed = await client.call_tool(
            "find", {"op": "workstream.list"}, raise_on_error=False
        )
        door = [
            pid
            for pid, command in _descendants(os.getpid())
            if any(part.endswith("arbora") for part in command[:2])
            and "stdio" in command
        ]
        engines = _find(f"--tcp-addr 127.0.0.1:{port}")
        return {
            "engine_pids": engines,
            "engine_listeners": {pid: _listeners(pid) for pid in engines},
            "instructions": client.instructions or "",
            "tools": tools,
            "workstreams": json.loads(listed.content[0].text),
            "door_listeners": {pid: _listeners(pid) for pid in door},
        }


@functools.cache
def _first_boot() -> dict[str, Any]:
    """One boot of the bundle's local door with nothing configured, shared by the proofs."""
    root = Path(tempfile.mkdtemp(prefix="local-door-"))
    port = _free_port()
    env = _environment(root, port)
    entry = _bundle_entry(root, env)
    assert entry["command"] == "arbora", entry
    try:
        facts = asyncio.run(_stdio_session(entry, env, port))
        facts["engine_data"] = sorted(
            path.name for path in (root / "data" / "arbora" / "engine").glob("*")
        )
        facts["port"] = port
        return facts
    finally:
        _stop(_find(f"--tcp-addr 127.0.0.1:{port}"))


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.8")
def test_first_boot_with_no_configuration_serves_the_registry_surface() -> None:
    facts = _first_boot()

    assert {"find", "ask", "write", "act", "manage", "why"} <= set(facts["tools"])
    assert facts["workstreams"]["ok"] is True
    assert facts["workstreams"]["result"]["value"]["workstreams"] == []


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.3")
def test_stdio_door_runs_the_local_engine_and_opens_no_socket() -> None:
    facts = _first_boot()

    assert len(facts["engine_pids"]) == 1
    (engine_listeners,) = facts["engine_listeners"].values()
    assert engine_listeners == {(LOOPBACK_HEX, facts["port"])}
    assert facts["engine_data"], "the engine keeps its data under the platform data dir"
    assert facts["door_listeners"], "the door process was found"
    assert all(not ports for ports in facts["door_listeners"].values())


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.3")
def test_stdio_session_is_the_local_operator() -> None:
    facts = _first_boot()

    assert facts["instructions"].startswith(BANNER)
    assert facts["workstreams"]["ok"] is True


async def _http_session(url: str, env: dict[str, str]) -> dict[str, Any]:
    async with Client(url, timeout=120) as client:
        tools = [tool.name for tool in await client.list_tools()]
        listed = await client.call_tool(
            "find", {"op": "workstream.list"}, raise_on_error=False
        )
        return {"tools": tools, "workstreams": json.loads(listed.content[0].text)}


def _wait_for(url: str, process: subprocess.Popen[bytes], seconds: float) -> None:
    import urllib.error
    import urllib.request

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        assert process.poll() is None, "the door exited before it listened"
        try:
            urllib.request.urlopen(url, timeout=2).close()  # noqa: S310
            return
        except urllib.error.HTTPError:
            return
        except OSError:
            time.sleep(1)
    pytest.fail("the streamable HTTP door never listened")


@pytest.fixture
def http_door() -> Iterator[tuple[str, dict[str, str], Path]]:
    """A streamable HTTP door in the explicit loopback no-auth mode over its own engine."""
    from medulla.server_binary import resolve_server_binary

    root = Path(tempfile.mkdtemp(prefix="http-door-"))
    engine_port, door_port = _free_port(), _free_port()
    env = _environment(root, engine_port)
    persist = root / "engine"
    persist.mkdir()
    engine = subprocess.Popen(  # noqa: S603  # nosec B603 - fixed argv
        [
            resolve_server_binary(),
            "--tcp-only",
            "--tcp-addr",
            f"127.0.0.1:{engine_port}",
            "--persist-dir",
            str(persist),
            "--auth-mode",
            "none",
        ],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    door_env = {
        **env,
        "ARBORA_AUTH_MODE": "none",
        "GRAPH_SERVICE_ENDPOINTS": f"tcp://127.0.0.1:{engine_port}",
    }
    door = subprocess.Popen(  # noqa: S603  # nosec B603 - fixed argv
        [
            "arbora",
            "--transport",
            "streamable-http",
            "--host",
            "127.0.0.1",
            "--port",
            str(door_port),
        ],
        env=door_env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        _wait_for(f"http://127.0.0.1:{door_port}/health/live", door, 180)
        yield f"http://127.0.0.1:{door_port}", env, root
    finally:
        for process in (door, engine):
            process.terminate()
            process.wait(timeout=30)


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.7")
def test_bundle_with_an_endpoint_reaches_the_streamable_http_door(
    http_door: tuple[str, dict[str, str], Path],
) -> None:
    endpoint, env, root = http_door

    entry = _bundle_entry(root, env, "--endpoint", endpoint)

    assert "command" not in entry
    assert entry["url"] == f"{endpoint}/mcp"
    facts = asyncio.run(_http_session(entry["url"], env))
    assert {"find", "ask", "write", "act", "manage", "why"} <= set(facts["tools"])
    assert facts["workstreams"]["ok"] is True
