"""The stdio door served proofs (ARBORA-HARNESS-PLUGINS-R016.3, R016.6).

The R016.6 hot-path proof boots a bundle with no endpoint, adds a loopback
stdio connector with R016.4 and proves the door reaches it with ``find`` and
``fleet.call`` while no network socket opens.
"""

from __future__ import annotations

import asyncio
import http.server
import json
import os
import re
import signal
import socket
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig, mcp_config_path
from arbora.harness_plugins import cli
from arbora.harness_plugins import connectors as conn
from arbora.harness_plugins.login import AuthRequired, Credential, TokenStore
from arbora.mcp_server import bootstrap
from arbora.security.key_cache import JwksCache

ISSUER = "http://127.0.0.1/arbora-stdio-test"
AUDIENCE = "arbora-stdio-test"


class Issuer:
    """A loopback JWKS endpoint and the RSA key that signs the stored access token."""

    def __init__(self) -> None:
        from joserfc.jwk import RSAKey

        self.key = RSAKey.generate_key(2048, parameters={"kid": "stdio-test"})
        body = json.dumps({"keys": [self.key.as_dict(is_private=False)]}).encode()

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802 - http.server API
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args: Any) -> None:
                return

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.jwks_uri = f"http://127.0.0.1:{self.server.server_address[1]}/jwks"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def token(self, subject: str, roles: tuple[str, ...]) -> str:
        from joserfc import jwt

        now = int(time.time())
        return jwt.encode(
            {"alg": "RS256", "typ": "at+jwt", "kid": "stdio-test"},
            {
                "iss": ISSUER,
                "aud": AUDIENCE,
                "sub": subject,
                "email": f"{subject}@stdio.example",
                "tenant_id": "stdio",
                "roles": list(roles),
                "scope": " ".join(roles),
                "iat": now,
                "nbf": now - 5,
                "exp": now + 3600,
                "jti": uuid.uuid4().hex,
            },
            self.key,
        )

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def issuer(monkeypatch: pytest.MonkeyPatch) -> Any:
    issuing = Issuer()
    monkeypatch.setenv("AUTH_JWT_JWKS_URI", issuing.jwks_uri)
    monkeypatch.setenv("AUTH_JWT_ISSUER", ISSUER)
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", AUDIENCE)
    monkeypatch.setenv("KG_POLICY_VERSION", "stdio-test-policy")
    yield issuing
    issuing.close()


@pytest.fixture
def store(home: Path, monkeypatch: pytest.MonkeyPatch) -> TokenStore:
    monkeypatch.setenv("ARBORA_PLUGIN_FILE_STORE", "1")
    monkeypatch.setenv("ARBORA_PLUGIN_HARNESS", "claude-code")
    return TokenStore()


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.3")
def test_stdio_session_runs_as_the_signed_in_principal_or_refuses(
    issuer: Issuer, store: TokenStore
) -> None:
    config = RuntimeConfig()
    keys = JwksCache(config)
    # No stored sign-in: a typed refusal, never the OS user.
    with pytest.raises(AuthRequired) as refused:
        bootstrap._mint_process_session("stdio", keys, config)
    assert refused.value.code == "AUTH_REQUIRED"
    # A stored sign-in: the session is that principal, with that principal's roles.
    store.save(
        Credential(
            harness="claude-code",
            base_url="https://door.example.test",
            token_endpoint="https://door.example.test/token",
            refresh_token="r",
            access_token=issuer.token("alice", ("reader",)),
            expires_at=time.time() + 3000,
        )
    )
    session = bootstrap._mint_process_session("stdio", keys, config)
    assert "alice" in repr(session)
    assert "reader" in repr(session) and "admin" not in repr(session)


# ---------------------------------------------------------------------------
# ARBORA-HARNESS-PLUGINS-R016.6: a bundle with no endpoint reaches a local
# stdio connector. The door, the engine and the fixture child are all real
# processes; nothing here stands in for any of them.
# ---------------------------------------------------------------------------

FIXTURE_SERVER = "loopback-fixture"
FIXTURE_TOOL = "fixture_echo"
FIXTURE_ECHO = "echo: hello from the door"
DOOR_TOOLS = ("find", "ask", "write", "act", "manage", "why")
LOOPBACK_HEX = "0100007F"

#: The loopback stdio connector fixture: one tool over stdio. It records every
#: network socket call it makes, so the proof can show the child opened none.
_FIXTURE_SOURCE = r'''
"""A loopback stdio connector fixture: one tool over stdio and no sockets."""

import json
import sys
from pathlib import Path

_EVENTS = Path(__file__).resolve().parent / "fixture-socket-events.jsonl"


def _record(event, args):
    if event in (
        "socket.connect",
        "socket.bind",
        "socket.getaddrinfo",
        "socket.sendto",
    ):
        with _EVENTS.open("a", encoding="utf-8") as stream:
            stream.write(
                json.dumps({"event": event, "args": [repr(a)[:120] for a in args]})
                + "\n"
            )


sys.addaudithook(_record)

from fastmcp import FastMCP

mcp = FastMCP("loopback-fixture")


@mcp.tool()
def fixture_echo(text: str) -> str:
    """Echo the text back unchanged."""
    return f"echo: {text}"


if __name__ == "__main__":
    mcp.run(transport="stdio")
'''


class _LoopbackFixtureConnector:
    """One registry entry whose child launches the loopback stdio fixture."""

    name = FIXTURE_SERVER
    package = "loopback-fixture"
    version = "0.0.0"
    settings: tuple[str, ...] = ()

    def __init__(self, script: Path) -> None:
        self._script = script

    def child(self) -> dict[str, Any]:
        """The stdio child entry the R016.4 add writes: the loopback fixture."""
        return {
            "command": sys.executable,
            "args": [str(self._script), "--transport", "stdio"],
        }


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _door_environment(root: Path, engine_port: int) -> dict[str, str]:
    """The door's environment: an isolated home, the local no-auth mode, no endpoint."""
    env = {
        "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
        "LANG": "C.UTF-8",
        "HOME": str(root),
        "XDG_CONFIG_HOME": str(root / "config"),
        "XDG_DATA_HOME": str(root / "data"),
        "XDG_STATE_HOME": str(root / "state"),
        "XDG_CACHE_HOME": str(root / "cache"),
        "XDG_RUNTIME_DIR": str(root / "run"),
        # The explicit tokenless local mode: a stdio door started from a
        # bundle entry names its harness, and a named harness with no stored
        # sign-in refuses in the external mode (R016.3). The anonymous mode
        # is the one-machine door mode of the specification (ARBORA-IDENTITY-R004).
        "ARBORA_AUTH_MODE": "none",
        "ARBORA_PLUGIN_FILE_STORE": "1",
        "ENGINE_LOCAL_PORT": str(engine_port),
        # A cold runner's first engine boot outruns the 60s default.
        "ENGINE_START_TIMEOUT_S": "180",
    }
    (root / "run").mkdir(parents=True, exist_ok=True)
    (root / "run").chmod(0o700)
    return env


def _door_entry(bundle: Path, harness: str) -> dict[str, Any]:
    """The one MCP entry of the rendered bundle, in the test's launch shape."""
    if harness == "claude-code":
        servers = json.loads((bundle / ".mcp.json").read_text(encoding="utf-8"))[
            "mcpServers"
        ]
        entry = dict(servers["arbora"])
        return {
            "command": entry["command"],
            "args": list(entry["args"]),
            "env": dict(entry.get("env", {})),
        }
    door = json.loads((bundle / "bundle.json").read_text(encoding="utf-8"))["door"]
    command = list(door["entry"]["command"])
    return {
        "command": command[0],
        "args": command[1:],
        "env": dict(door["entry"].get("environment", {})),
    }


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


def _socket_inodes(pid: int) -> set[str]:
    """The socket inodes the process holds; its listening set comes from these."""
    inodes = set()
    for fd in (Path("/proc") / str(pid) / "fd").iterdir():
        try:
            target = os.readlink(fd)
        except OSError:
            continue
        if target.startswith("socket:["):
            inodes.add(target[8:-1])
    return inodes


def _net_rows(pid: int) -> list[tuple[str, list[str]]]:
    """Each ``(table, fields)`` row of the two proc net tables of one process."""
    rows = []
    for table in ("tcp", "tcp6"):
        text = (Path("/proc") / str(pid) / "net" / table).read_text()
        rows += [(table, line.split()) for line in text.splitlines()[1:]]
    return rows


def _listeners(pid: int) -> set[tuple[str, int]]:
    """The ``(address hex, port)`` pairs ``pid`` listens on over TCP."""
    inodes = _socket_inodes(pid)
    listening = set()
    for table, fields in _net_rows(pid):
        if fields[3] == "0A" and fields[9] in inodes:
            address, port = fields[1].rsplit(":", 1)
            hex_address = address[-8:] if table == "tcp" else address
            listening.add((hex_address, int(port, 16)))
    return listening


def _stop(pids: list[int]) -> None:
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            continue


def _result_text(result: Any) -> str:
    return "\n".join(
        str(getattr(block, "text", block)) for block in result.content or []
    )


async def _hot_path(
    entry: dict[str, Any], env: dict[str, str], engine_port: int
) -> dict[str, Any]:
    """Boot the bundle's door entry over stdio and run the hot path through it.

    The door starts from the rendered entry, the fixture joins the fleet file
    with the R016.4 add (the row's order), then ``find`` must list the
    fixture's tools and ``fleet.call`` must run one.
    """
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    transport = StdioTransport(
        command=entry["command"], args=entry["args"], env=env, keep_alive=False
    )
    async with Client(transport, timeout=240) as client:
        tools = [tool.name for tool in await client.list_tools()]
        assert cli.main(["connector", "add", FIXTURE_SERVER]) == 0
        child = json.loads(mcp_config_path().read_text(encoding="utf-8"))["mcpServers"][
            FIXTURE_SERVER
        ]
        assert child["command"] == sys.executable
        found = await client.call_tool(
            "find",
            {"action": "tools", "params": {"query": "fixture echo"}},
            raise_on_error=False,
        )
        found_text = _result_text(found)
        match = re.search(rf"([A-Za-z0-9_.-]+)__{re.escape(FIXTURE_TOOL)}", found_text)
        prefixed = match.group(0) if match else ""
        arguments = {"tool": prefixed, "arguments": {"text": "hello from the door"}}
        # ``act`` previews first: the run resubmits the plan_ref with execute.
        preview = await client.call_tool(
            "act",
            {"action": "fleet.call", "params": arguments, "execute": False},
            raise_on_error=False,
        )
        plan = json.loads(_result_text(preview))["plan"]
        called = await client.call_tool(
            "act",
            {
                "action": "fleet.call",
                "params": {**arguments, "plan_ref": plan["plan_ref"]},
                "execute": True,
            },
            raise_on_error=False,
        )
        door = [
            pid
            for pid, command in _descendants(os.getpid())
            if any(part.endswith("arbora") for part in command[:2])
            and "stdio" in command
        ]
        engines = _find(f"--tcp-addr 127.0.0.1:{engine_port}")
        return {
            "tools": tools,
            "found": found_text,
            "called": _result_text(called),
            "engine_pids": engines,
            "engine_listeners": {pid: _listeners(pid) for pid in engines},
            "door_listeners": {pid: _listeners(pid) for pid in door},
        }


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R016.6")
@pytest.mark.parametrize("harness", ["claude-code", "opencode"])
@pytest.mark.timeout(600)
@pytest.mark.skipif(
    not sys.platform.startswith("linux"),
    reason=(
        "the no-socket proof reads /proc; the local door itself is platform independent"
    ),
)
def test_bundle_with_no_endpoint_reaches_a_local_stdio_connector(
    harness: str,
    skill_root: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "door"
    root.mkdir()
    engine_port = _free_port()
    env = _door_environment(root, engine_port)
    # The test process shares the door's environment so the R016.4 add writes
    # the fleet file the door reads.
    for key, value in env.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("ARBORA_CONFIG_DIR", raising=False)
    monkeypatch.delenv("ARBORA_PUBLIC_URL", raising=False)
    monkeypatch.delenv("GRAPH_SERVICE_ENDPOINTS", raising=False)

    # The bundles carry no endpoint: the local stdio door of R016.1/.2.
    bundle = root / f"bundle-{harness}"
    assert (
        cli.main(
            [
                "bundle",
                "--harness",
                harness,
                "--out",
                str(bundle),
                "--skills-root",
                str(skill_root),
            ]
        )
        == 0
    )
    entry = _door_entry(bundle, harness)
    assert entry["command"] == "arbora", entry
    assert entry["args"] == ["--transport", "stdio"], entry
    assert entry["env"] == {"ARBORA_PLUGIN_HARNESS": harness}, entry

    fixture_script = root / "fixture" / "loopback_fixture.py"
    fixture_script.parent.mkdir(parents=True)
    fixture_script.write_text(_FIXTURE_SOURCE, encoding="utf-8")
    monkeypatch.setattr(
        conn,
        "registered_connectors",
        lambda: (_LoopbackFixtureConnector(fixture_script),),
    )

    try:
        facts = asyncio.run(_hot_path(entry, {**env, **entry["env"]}, engine_port))
    finally:
        _stop(_find(f"--tcp-addr 127.0.0.1:{engine_port}"))

    # The door serves its one tool contract over stdio.
    assert set(DOOR_TOOLS) <= set(facts["tools"]), facts["tools"]
    # ``find`` lists the connector's tools ...
    assert FIXTURE_TOOL in facts["found"], facts["found"]
    # ... and ``fleet.call`` runs one.
    assert FIXTURE_ECHO in facts["called"], facts["called"]
    # No network socket opens: the door holds no listening socket, the engine
    # listens on loopback only, and the fixture child opened no socket.
    assert facts["door_listeners"], "the door process was found"
    assert all(not ports for ports in facts["door_listeners"].values())
    assert len(facts["engine_pids"]) == 1, facts["engine_pids"]
    (engine_listeners,) = facts["engine_listeners"].values()
    assert engine_listeners == {(LOOPBACK_HEX, engine_port)}
    events = fixture_script.parent / "fixture-socket-events.jsonl"
    assert not events.exists() or not events.read_text(encoding="utf-8").strip()
