"""A call that goes past ``fleet.call`` never does what a person decides (R077.2)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastmcp import Client, FastMCP
from meristem.host_ports import HostToolError
from pydantic_ai.mcp import MCPToolset

from arbora.api.errors import FleetRefusal
from arbora.core.settings import RuntimeConfig
from arbora.fleet import client_toolsets, release_proof, unasked_call
from arbora.fleet.client_toolsets import build_url_toolset, open_tool_client
from tests._stated_calls import stated_packs

pytestmark = pytest.mark.spec("ARBORA-FLEET-R077.2")

READ = {"readOnlyHint": True, "destructiveHint": False}
WRITE = {"destructiveHint": False}
#: The hints of a tool, whether it has a ``confirm`` argument, what the call brings, and
#: whether it may leave without a question.
CASES = {
    "read": (READ, False, {}, True),
    "stated write": (WRITE, False, {}, True),
    "write that no pack states": (WRITE, False, {}, False),
    "destructive": ({"destructiveHint": True}, False, {}, False),
    "undeclared": (None, False, {}, False),
    "declares confirm": (WRITE, True, {}, False),
    "read that brings confirm": (READ, True, {"confirm": True}, False),
    "destructive with confirm": (
        {"destructiveHint": True},
        True,
        {"confirm": True},
        False,
    ),
    "unknown claim": (READ, False, {"approved": True}, False),
    "false claim that the tool has not": (READ, False, {"approved": False}, False),
}


def _server(hints: Any, declares: bool) -> tuple[FastMCP, list[str]]:
    server, ran = FastMCP("files"), []

    def plain(path: str = "") -> str:
        ran.append(path)
        return "done"

    def confirming(confirm: bool = False) -> str:
        ran.append(str(confirm))
        return "done"

    chosen = confirming if declares else plain
    server.tool(chosen, name="handle_files", annotations=hints)
    return server, ran


async def _through_client(server: FastMCP, given: dict[str, Any], **how: Any) -> None:
    config = how.pop("config", RuntimeConfig())
    async with open_tool_client(server, config=config, **how) as client:
        await client.call_tool("handle_files", given)


async def _through_toolset(server: FastMCP, given: dict[str, Any], **how: Any) -> None:
    """The toolset of an address; its requests go to ``server`` instead."""
    config = how.pop("config", RuntimeConfig())
    toolset = build_url_toolset("http://127.0.0.1:9/mcp", config=config, **how)
    await _call(toolset, server, given)


async def _through_file(
    server: FastMCP, given: dict[str, Any], tmp_path: Path, **how: Any
) -> None:
    config = how.pop("config", RuntimeConfig())
    config.mcp_http_allowed_private_hosts = ["127.0.0.1"]
    path = tmp_path / "servers.json"
    path.write_text('{"mcpServers": {"files": {"url": "http://127.0.0.1:9/mcp"}}}')
    (toolset,) = client_toolsets.load_config_toolsets(path, config=config, **how)
    leaves: list[Any] = []
    toolset.apply(leaves.append)
    await _call(leaves[0], server, given)


async def _call(toolset: MCPToolset, server: FastMCP, given: dict[str, Any]) -> None:
    async with Client(server) as client:
        toolset.client = client

        async def send(name: str, arguments: Any, _meta: Any = None) -> Any:
            return await client.call_tool(name, arguments)

        hook = toolset.process_tool_call
        assert hook is not None
        await hook(cast(Any, SimpleNamespace()), cast(Any, send), "handle_files", given)


WAYS = ("client", "toolset", "file")


async def _send(
    way: str, server: FastMCP, given: dict[str, Any], tmp_path: Path, **how: Any
) -> None:
    if way == "client":
        await _through_client(server, given, **how)
    elif way == "toolset":
        await _through_toolset(server, given, **how)
    else:
        await _through_file(server, given, tmp_path, **how)


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("case", CASES)
async def test_a_call_that_would_ask_is_refused_by_name(
    way: str, case: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    hints, declares, given, leaves = CASES[case]
    server, ran = _server(hints, declares)
    packs = stated_packs(
        *(("", "handle_files"), ("files", "handle_files")), evidence="evidence:1"
    )
    monkeypatch.setattr(release_proof, "proven_evidence", lambda _: "evidence:1")
    if leaves:
        await _send(way, server, given, tmp_path, declarations=packs)
        assert ran == [""]
        return
    with pytest.raises((HostToolError, FleetRefusal)) as refused:
        await _send(way, server, given, tmp_path)
    assert "CONFIRMATION_REQUIRED" in str(refused.value)
    assert "handle_files" in str(refused.value)
    assert ran == []


@pytest.mark.parametrize("way", WAYS)
async def test_the_accepted_pack_counts_beside_the_hint(
    way: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The record says destructive while the server calls its tool a write."""
    server, ran = _server(WRITE, False)

    def kept() -> Any:
        return {name: {"handle_files": "destructive"} for name in ("", "files")}

    monkeypatch.setattr(unasked_call, "recorded_effects", kept)
    with pytest.raises((HostToolError, FleetRefusal)):
        await _send(way, server, {}, tmp_path)
    assert ran == []


async def test_the_operators_list_counts(tmp_path: Path) -> None:
    server, ran = _server(READ, False)
    config = RuntimeConfig()
    config.fleet_always_ask = {"files": "all"}
    with pytest.raises(FleetRefusal):
        await _send("file", server, {}, tmp_path, config=config)
    assert ran == []


async def test_a_tool_that_the_server_does_not_list_is_refused() -> None:
    with pytest.raises(HostToolError, match="purge"):
        async with open_tool_client(FastMCP("x"), config=RuntimeConfig()) as client:
            await client.call_tool("purge")
