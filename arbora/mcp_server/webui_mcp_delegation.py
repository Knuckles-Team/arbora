"""Arbora-native MCP helpers injected into the colocated Overstory.

Every operation is submitted asynchronously to the served multiplexer's
owner loop. The WebUI never imports AU's server adapters, opens a second MCP
connection, or keeps a second catalog/probe cache.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from functools import partial
from types import SimpleNamespace
from typing import Any, TypedDict

from fastmcp.exceptions import ToolError

from arbora.api.domain.ingest.source_readers import SourceReaders
from arbora.fleet.child_mounts import provider_tools
from arbora.fleet.child_payload_bounds import (
    assert_bounded_delegated_value,
    child_result_payload,
)
from arbora.fleet.multiplexer import MCPMultiplexer, require_fleet_capability
from arbora.fleet.shared_multiplexer import run_on_served_multiplexer
from arbora.fleet.source_access import SourceAccess, bind_source_readers
from arbora.mcp_server.host_caches import ToolTable
from arbora.security.session import current_session


class WebUiMcpDelegation(TypedDict):
    """Workspace-helper contract consumed by ``overstory``."""

    list_mcp_server_tools: Callable[..., Awaitable[list[dict[str, Any]]]]
    call_mcp_tool: Callable[..., Awaitable[Any]]
    read_mcp_resource: Callable[..., Awaitable[dict[str, str]]]


#: The served host's own server name. It is native, never a catalog child.
NATIVE_SERVER_NAME = "arbora"


async def _native_server_tools(
    tools: ToolTable, mux: MCPMultiplexer
) -> list[dict[str, Any]]:
    """List the registered native tools that ``_call_native_tool`` admits."""
    require_fleet_capability("discover")
    host = mux._host_mcp
    if host is None:
        raise ToolError("Native Arbora tool surface is unavailable")
    return [
        {
            "name": name,
            "description": getattr(tool, "description", "") or "",
            "inputSchema": getattr(tool, "parameters", None) or {},
        }
        for name, tool in sorted(provider_tools(host).items())
        if name in tools or name in tools.verbs
    ]


async def _child_server_tools(
    server_name: str, mux: MCPMultiplexer
) -> list[dict[str, Any]]:
    """The tools of a connector, for a person who may open it (ARBORA-IDENTITY-R047)."""
    _require_open(server_name, mux)
    return await mux.delegated_server_tools(server_name)


def _require_open(server_name: str, mux: MCPMultiplexer) -> None:
    """Refuse who is neither a reader nor a writer, before the server is asked."""
    session = current_session()
    if session is None:
        raise ToolError("Verified caller session required")
    person = SimpleNamespace(principal=session.actor.actor_id, session=session)
    access = SourceAccess(bind_source_readers(SourceReaders(), mux))
    if not access.may_open(server_name, person):
        raise ToolError("POLICY_DENIED")


async def _list_mcp_server_tools(
    tools: ToolTable, *, server_name: str
) -> list[dict[str, Any]]:
    async def list_tools(mux: MCPMultiplexer) -> list[dict[str, Any]]:
        native = {NATIVE_SERVER_NAME: partial(_native_server_tools, tools)}
        lister = native.get(server_name, partial(_child_server_tools, server_name))
        return await lister(mux)

    return await run_on_served_multiplexer(list_tools)


async def _call_native_tool(
    tools: ToolTable,
    mux: MCPMultiplexer,
    *,
    tool_name: str,
    arguments: dict[str, Any],
    timeout: float,
) -> Any:
    """Invoke only registered native tools through the served middleware chain."""
    from arbora.mcp_server import runtime

    require_fleet_capability("delegate")
    assert_bounded_delegated_value(arguments)
    if current_session() is None:
        raise ToolError("Verified caller session required")
    host = mux._host_mcp
    if host is None or tool_name not in tools.verbs.keys():
        raise ToolError("Native Arbora tool is unavailable")
    with runtime.verified_tool_session_scope(tools.authority):
        result = await asyncio.wait_for(
            host.call_tool(tool_name, arguments, run_middleware=True), timeout=timeout
        )
    return child_result_payload(result)


async def _call_connector_tool(
    tools: ToolTable,
    mux: MCPMultiplexer,
    server_name: str,
    *,
    tool_name: str,
    arguments: dict[str, Any],
    timeout: float,
) -> Any:
    """Call one connector tool as the signed-in person, through ``fleet.call``.

    Rights, confirmation, approval and audit are those of the served operation
    (ARBORA-OPS-R918.30). A tool that asks a person is refused here: the page has no place
    to confirm it, and the plan waits with the person's approvals.
    """
    assert_bounded_delegated_value(arguments)
    params = {"server": server_name, "tool": tool_name, "arguments": arguments}
    return await _served(tools, mux, "act", "fleet.call", params, timeout)


async def _served(
    tools: ToolTable,
    mux: MCPMultiplexer,
    verb: str,
    op: str,
    params: dict[str, Any],
    timeout: float,
) -> Any:
    """The value of one served operation that the signed-in person runs."""
    from arbora.mcp_server import runtime

    require_fleet_capability("delegate")
    if current_session() is None:
        raise ToolError("Verified caller session required")
    ask = tools.verbs.get(verb)
    if ask is None:
        raise ToolError("Connector calls are unavailable")
    with runtime.verified_tool_session_scope(tools.authority):
        envelope = await asyncio.wait_for(ask(op=op, params=params), timeout=timeout)
    value = _connector_value(envelope)
    assert_bounded_delegated_value(value)
    return value


def _connector_value(envelope: Any) -> Any:
    """The answer of the connector in the envelope of ``act``; a refusal is raised."""
    if envelope.get("ok") is not True:
        raise ToolError(str(envelope.get("error", {}).get("code") or "UNAVAILABLE"))
    if "plan" in envelope.get("meta", {}):
        raise ToolError("CONFIRMATION_REQUIRED")
    result = envelope.get("result")
    return result["value"] if isinstance(result, Mapping) else result


async def _call_mcp_tool(
    tools: ToolTable,
    *,
    server_name: str,
    tool_name: str,
    arguments: dict[str, Any],
    timeout: float = 30.0,
) -> Any:
    async def call_tool(mux: MCPMultiplexer) -> Any:
        native = {NATIVE_SERVER_NAME: partial(_call_native_tool, tools, mux)}
        dispatch = native.get(
            server_name, partial(_call_connector_tool, tools, mux, server_name)
        )
        return await dispatch(
            tool_name=tool_name,
            arguments=arguments,
            timeout=timeout,
        )

    return await run_on_served_multiplexer(call_tool)


async def _read_mcp_resource(
    tools: ToolTable, *, server_name: str, uri: str, timeout: float = 30.0
) -> dict[str, str]:
    """Read one resource as the signed-in person, through ``fleet.resources.read``."""
    params = {"server": server_name, "uri": uri}

    async def read_resource(mux: MCPMultiplexer) -> dict[str, str]:
        return await _served(tools, mux, "ask", "fleet.resources.read", params, timeout)

    return await run_on_served_multiplexer(read_resource)


def webui_mcp_delegation_helpers(tools: ToolTable) -> WebUiMcpDelegation:
    """Return the three governed helpers backed by the served authority."""
    return WebUiMcpDelegation(
        list_mcp_server_tools=partial(_list_mcp_server_tools, tools),
        call_mcp_tool=partial(_call_mcp_tool, tools),
        read_mcp_resource=partial(_read_mcp_resource, tools),
    )
