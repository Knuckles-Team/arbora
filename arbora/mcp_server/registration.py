"""Prepared ten-tool MCP surface; only the process owner activates registration."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from fastmcp.exceptions import ToolError
from fastmcp.server.middleware import Middleware
from fastmcp.tools import FunctionTool, ToolResult
from mcp.types import TextContent

from arbora.api.errors import FleetRefusal
from arbora.api.invoke.steps import surface_caller_admitted
from arbora.api.mcp.resources import register_resources
from arbora.api.mcp.verbs import (
    VERBS,
    MCPProjection,
    dispatch_verb,
    invoke_and_render,
    make_verb,
)
from arbora.fleet.gateway_ops import native_dispatch_scope
from arbora.fleet.multiplexer_guards import item_binding
from arbora.fleet.multiplexer_ops import MultiplexerOps
from arbora.fleet.session_loads import LoadGrant

FLEET_OPERATIONS = MappingProxyType(
    {
        "find_tools": "fleet.catalog.search",
        "load_tools": "fleet.tools.load",
        "unload_tools": "fleet.tools.unload",
        "multiplexer_status": "fleet.status",
    }
)
RESIDENT_NAMES = (*VERBS, *FLEET_OPERATIONS)
_AUTHORITY_REFUSALS = frozenset(
    {
        "UNAUTHENTICATED",
        "PRINCIPAL_NOT_ALLOWED",
        "SCOPE_REQUIRED",
        "POLICY_DENIED",
        "POLICY_UNAVAILABLE",
        "SUBJECT_ACCESS_DENIED",
        "UNKNOWN_TOOL",
    }
)


def _tool_result(payload: dict[str, Any]) -> ToolResult:
    return ToolResult(
        content=[
            TextContent(type="text", text=json.dumps(payload, sort_keys=True)[:1000])
        ],
        structured_content=payload,
    )


def _native_result(payload: dict[str, Any]) -> ToolResult:
    """Preserve the MCP wire result carried by the fleet operation result."""
    from arbora.fleet.fleet_loader import tool_result_from_child
    from arbora.fleet.multiplexer import mcp_types

    result = payload["result"]
    child = result.get("value") if isinstance(result, Mapping) else None
    if not isinstance(child, Mapping) or "content" not in child:
        return _tool_result(payload)
    wire = mcp_types.CallToolResult.model_validate(child)
    error = getattr(wire, "is_error", None)
    if bool(error if error is not None else getattr(wire, "isError", False)):
        raise ToolError("delegated_child_tool_failed")
    return tool_result_from_child(wire)


def make_fleet_tool(name: str, projection: MCPProjection) -> FunctionTool:
    """Project existing fleet operation schemas through the shared invocation path."""
    op = projection.registry[FLEET_OPERATIONS[name]]

    async def call(**params: Any) -> ToolResult:
        payload = await dispatch_verb(
            op.verb.value, projection, op=op.id, params=params
        )
        return _tool_result(payload)

    return FunctionTool(
        name=name,
        description=op.summary,
        parameters=op.params.model_json_schema(),
        fn=call,
    )


async def _visible_names_for(
    projection: MCPProjection,
    ops: MultiplexerOps,
    session_key_for: Callable[[Any], str | None],
) -> frozenset[str]:
    """The caller's loaded fleet tools, or none when this request names no
    admitted caller.

    The visibility middleware only routes and raises no denial of its own
    (ARBORA-OPS-R035.1): a list request whose caller is not admitted — a
    network transport binds no ambient session for a list — routes to the
    resident and host tools, and authorization happens in the invocation
    pipeline, never here. The dispatch path keeps the strict
    :meth:`FleetMCPBinding.request_context`.
    """
    caller = projection.caller_for_request()
    if not surface_caller_admitted(caller):
        return frozenset()
    key = session_key_for(caller)
    if not isinstance(key, str) or not key:
        return frozenset()
    # Stored pins re-check under the current scopes and policy and reload
    # what passes, before invisible grants are revoked (R059.4).
    await ops.restore_pins(caller, key)
    await ops.revoke_invisible(caller, key)
    await ops.redeliver_pending(key)
    return frozenset(ops.sessions.loaded(key))


@dataclass(frozen=True, slots=True)
class FleetMCPBinding:
    """Request-local identity and the one catalog/session service supplied by E.

    The catalog's invoke adapter must already bind the same projection services.
    No cached caller or second session store is created here.
    """

    projection: MCPProjection
    ops: MultiplexerOps
    session_key_for: Callable[[Any], str | None]

    def request_context(self) -> tuple[Any, str]:
        caller = self.projection.caller_for_request()
        if not surface_caller_admitted(caller):
            raise ToolError("UNAUTHENTICATED")
        key = self.session_key_for(caller)
        if not isinstance(key, str) or not key:
            raise ToolError("UNAUTHENTICATED")
        return caller, key

    async def visible_names(self) -> frozenset[str]:
        """The caller's loaded fleet tools, or none when this request names no
        admitted caller (:func:`_visible_names_for`).
        """
        return await _visible_names_for(self.projection, self.ops, self.session_key_for)

    def _dispatch_fence(self, grant: LoadGrant, caller: Any) -> Callable[..., None]:
        def fence(server: str, tool: str, current: Any, commit: bool) -> None:
            target_matches = grant.binding == (grant.item, "tool", server, tool)
            caller_matches = current is None or (
                current.principal == caller.principal
                and current.tenant == caller.tenant
                and self.session_key_for(current) == grant.key
            )
            if not target_matches or not caller_matches:
                raise FleetRefusal("UNKNOWN_TOOL", server, tool)
            accepted = (
                self.ops.sessions.dispatch(grant)
                if commit
                else self.ops.sessions.current(grant)
            )
            if not accepted:
                raise FleetRefusal("UNKNOWN_TOOL", server, tool)

        return fence

    async def _invoke_native(
        self, grant: LoadGrant, caller: Any, arguments: Mapping[str, Any]
    ) -> dict[str, Any]:
        await self.ops.revoke_invisible(caller, grant.key)
        await self.ops.redeliver_pending(grant.key)
        item = await self.ops.catalog.get(grant.item, caller)
        if (
            item is None
            or item.kind != "tool"
            or not item.server
            or item_binding(item) != grant.binding
            or not self.ops.sessions.current(grant)
        ):
            self.ops.sessions.revoke(grant)
            await self.ops.redeliver_pending(grant.key)
            raise ToolError("UNKNOWN_TOOL")
        with native_dispatch_scope(self._dispatch_fence(grant, caller)):
            payload = await invoke_and_render(
                self.projection,
                caller,
                "fleet.call",
                {
                    "server": item.server,
                    "tool": item.name,
                    "arguments": dict(arguments),
                },
                plan_ref=None,
                idempotency_key=None,
                resolution=None,
            )
        # Replay/preview has no child dispatch, but still consumes this request's
        # one-shot only if its original load generation remains current.
        if payload["ok"] and not grant.dispatched:
            if not self.ops.sessions.dispatch(grant):
                raise ToolError("UNKNOWN_TOOL")
        return payload

    async def call_native(self, name: str, arguments: Mapping[str, Any]) -> ToolResult:
        caller, key = self.request_context()
        item_id = self.ops.catalog_id_for_native(name)
        grant = self.ops.sessions.acquire(key, item_id) if item_id else None
        if grant is None:
            raise ToolError("UNKNOWN_TOOL")
        try:
            payload = await self._invoke_native(grant, caller, arguments)
        finally:
            self.ops.sessions.release(grant)
        await self.ops.redeliver_pending(key)
        if not payload["ok"]:
            if payload["error"]["code"] in _AUTHORITY_REFUSALS:
                self.ops.sessions.revoke(grant)
                await self.ops.redeliver_pending(key)
            raise ToolError(json.dumps(payload, sort_keys=True))
        return _native_result(payload)


class GovernedSessionVisibility(Middleware):
    """Route visibility using the catalog service; policy remains in its owner."""

    def __init__(
        self, binding: FleetMCPBinding, host_tools: frozenset[str] = frozenset()
    ) -> None:
        self.binding = binding
        # Tools the host registered before attachment (the MCP Apps launchers)
        # are not fleet tools; only fleet-mounted tools are session-filtered.
        self.host_tools = host_tools

    async def on_list_tools(self, context: Any, call_next: Any) -> Any:
        loaded = await self.binding.visible_names()
        tools = await call_next(context)
        return [
            tool
            for tool in tools
            if tool.name in RESIDENT_NAMES
            or tool.name in self.host_tools
            or self.binding.ops.catalog_id_for_native(tool.name) in loaded
        ]


async def _require_unbound_surface(
    mcp: Any, multiplexer: Any, binding: FleetMCPBinding
) -> None:
    """The host's own tools (the MCP Apps launchers) may exist; a resident tool may not."""
    registered = {tool.name for tool in await mcp.list_tools()}
    if (
        registered & set(RESIDENT_NAMES)
        or getattr(multiplexer, "_governed_fleet", None) is not None
    ):
        raise RuntimeError("MCP surface must be empty and unbound before registration")
    if binding.projection.services is None or not callable(binding.projection.invoke):
        raise RuntimeError("shared invocation services are required")


async def _attach_resident_tools(mcp: Any, binding: FleetMCPBinding) -> None:
    tools = [make_verb(name, binding.projection) for name in VERBS]
    tools.extend(make_fleet_tool(name, binding.projection) for name in FLEET_OPERATIONS)
    for tool in tools:
        mcp.add_tool(tool)
    names = {tool.name for tool in await mcp.list_tools()}
    if not set(RESIDENT_NAMES) <= names:
        raise RuntimeError("MCP resident attachment was incomplete")


def _attach_pinned_tools(mcp: Any, binding: Any) -> frozenset[str]:
    """Register the operator-pinned direct tools; return their names."""
    from arbora.api.mcp.pinned import make_all

    pinned = make_all(binding.projection)
    for tool in pinned:
        mcp.add_tool(tool)
    return frozenset(tool.name for tool in pinned)


async def register_mcp_tools(
    mcp: Any, multiplexer: Any, binding: FleetMCPBinding
) -> Any:
    """Attach the resident tools once at startup; an attachment failure aborts it.

    ``arbora.mcp_server.server`` calls this after the fleet multiplexer is
    attached and the gateway is bound (ARBORA-OPS-R035.2). It is the only path
    that registers the six verbs and the four fleet tools. Tools the host
    registered before it, such as the MCP Apps launchers, stay registered and
    visible. Native mounts afterwards use the mux factory.
    """
    await _require_unbound_surface(mcp, multiplexer, binding)
    host_tools = frozenset(tool.name for tool in await mcp.list_tools())
    await _attach_resident_tools(mcp, binding)
    host_tools = host_tools | _attach_pinned_tools(mcp, binding)
    register_resources(
        mcp,
        binding.projection.registry,
        binding.projection.caller_for_request,
        binding.projection.policy_gate,
    )
    mcp.add_middleware(GovernedSessionVisibility(binding, host_tools))
    # ARBORA-FLEET-R102: the door lists and serves the admitted connectors' items.
    from arbora.mcp_server.door_content import ConnectorContentDoor

    door = ConnectorContentDoor(binding)
    mcp.add_middleware(door)
    multiplexer._governed_fleet = binding
    return door
