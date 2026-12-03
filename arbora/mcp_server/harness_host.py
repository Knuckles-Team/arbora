"""arbora registers itself as the agent harness's host at startup.

CONCEPT:ARBORA-HOST.harness.host-bindings

The harness (``meristem``) never serves tools or parses the fleet
catalog. Its ``HostPorts`` record fails closed until arbora builds these
bindings (``arbora.mcp_server.harness_ports.build_host_ports``):

* a **native toolset provider** that binds a caller-granted subset of
  arbora's own served operations for one in-process delegation, dispatched
  through the governed ``_execute_tool`` path (no self-HTTP), plus the flag and
  friction tools every run binds (ARBORA-HOST-R040.5);
* a **fleet catalog provider** mapping each fleet server arbora serves to its
  public tool prefix and client endpoint, read from the exact multiplexer
  arbora serves; and
* a **remote toolset provider** and a **tool client factory**
  (:mod:`arbora.fleet.client_toolsets`): arbora's MCP client, carrying
  its outbound service credential; and
* an **authority keepalive** factory that renews the caller's renewable
  session lease for the whole of one delegation.

This module holds the providers' bodies; the record that carries them lives on
``HostContext.runs.ports`` and no module-level registration exists.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
from collections.abc import Callable, Mapping
from typing import Any

from arbora.mcp_server.host_caches import ToolTable

logger = logging.getLogger(__name__)


def _runtime() -> Any:
    from arbora.mcp_server import runtime

    return runtime


#: The run-scoped tool each of the harness's two knowledge tools raises through (R093).
_KNOWLEDGE_DESCRIPTIONS = {
    "knowledge_flag": (
        "Flag that a skill, term, source or topic is missing (kind 'missing') or "
        "wrong (kind 'wrong'): name the target reference, what you observed and, "
        "if you know it, the correction."
    ),
    "skills_friction_report": (
        "Report friction with a skill: what you tried, what you expected, what "
        "happened and, if you know it, a proposed fix."
    ),
}


class KnowledgeToolRefused(RuntimeError):
    """A flag or friction call the served operation refused; carries the stable code."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _knowledge_tool_names() -> frozenset[str]:
    from meristem.harness.knowledge_tools import TOOL_OPERATIONS

    return frozenset(name for name, _operation in TOOL_OPERATIONS)


def available_tools(tools: ToolTable) -> tuple[str, ...]:
    served = tools.keys() | tools.verbs.keys()
    # The two knowledge tools dispatch through the served ``write`` verb, so a host
    # that serves no ``write`` verb offers neither and the harness refuses the plan.
    knowledge = _knowledge_tool_names() if "write" in tools.verbs else frozenset()
    return tuple(sorted(served | knowledge))


def _operation_params(operation: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    """The served operation's params for one harness call.

    The harness sends the engine's own request bodies; the operation takes them flat,
    names no tenant or reporter (the verified caller is both) and omits an empty
    trace node.
    """
    if operation == "skills.friction.report":
        body = dict(arguments["report"])
        for caller_field in ("tenant_id", "reported_by"):
            body.pop(caller_field, None)
    else:
        body = {key: value for key, value in arguments.items() if key != "op"}
    if body.get("trace_node_id") == "":
        body.pop("trace_node_id")
    return body


def _knowledge_tools(tools: ToolTable, run_id: str) -> dict[str, Callable[..., Any]]:
    """The harness's flag and friction callables, calling the served ``write`` verb."""
    from meristem.harness.knowledge_tools import build_knowledge_tools

    write = tools.verbs.get("write")
    if write is None:
        raise RuntimeError("requested native Arbora tool is unavailable")

    async def call(operation: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        params = _operation_params(operation, arguments)
        digest = hashlib.sha256(
            json.dumps(params, sort_keys=True).encode("utf-8")
        ).hexdigest()[:24]
        envelope = await write(
            op=operation, params=params, idempotency_key=f"{run_id}:{digest}"
        )
        if not envelope.get("ok"):
            error = envelope.get("error")
            code = error.get("code") if isinstance(error, Mapping) else None
            raise KnowledgeToolRefused(str(code or "UNAVAILABLE"))
        value = (envelope.get("result") or {}).get("value")
        return value if isinstance(value, Mapping) else {}

    return build_knowledge_tools(call, run_id=run_id, trace_node_id=lambda: "")


def build_toolset(
    tools: ToolTable,
    tool_names: list[str],
    toolset_id: str,
    emit: Callable[[dict[str, Any]], None],
) -> Any:
    """One in-process native toolset; ``emit`` receives each served intent call event."""
    from pydantic_ai import Tool
    from pydantic_ai.toolsets.function import FunctionToolset

    knowledge = _knowledge_tool_names()
    served = [name for name in tool_names if name not in knowledge]
    wanted = [name for name in tool_names if name in knowledge]
    toolset = (
        _runtime().build_native_arbora_toolset(
            served, tools, toolset_id=toolset_id, emit=emit
        )
        if served
        else FunctionToolset([], id=toolset_id, metadata={"arbora_native": True})
    )
    if wanted:
        run_id = toolset_id[4:] if toolset_id.startswith("run-") else ""
        callables = _knowledge_tools(tools, run_id)
        for name in wanted:
            schema = Tool(callables[name], name=name)
            toolset.add_tool(
                Tool.from_schema(
                    callables[name],
                    name=name,
                    description=_KNOWLEDGE_DESCRIPTIONS[name],
                    json_schema=schema.function_schema.json_schema,
                )
            )
    return toolset


def keepalive(authority: Any) -> contextlib.AbstractAsyncContextManager[None]:
    """The authority keepalive scope of one host's process authority."""
    return _runtime().authority_keepalive_scope(authority)


def fleet_catalog_view(multiplexer: Any) -> Callable[[], Mapping[str, Any]]:
    """A provider over ``multiplexer``'s mountable catalog.

    Each entry carries the collision-free public prefix arbora serves the
    server under and its resolved (non-secret) client URL. A server whose
    entry cannot be rendered is left out rather than invented.
    """
    from meristem.host_ports import FleetServer

    def view() -> dict[str, FleetServer]:
        from arbora.fleet.child_transport import resolve_runtime_value

        servers: dict[str, FleetServer] = {}
        for name, config in dict(multiplexer.load_catalog()).items():
            if not isinstance(name, str) or not name.strip():
                continue
            url = ""
            if isinstance(config, dict) and config.get("url"):
                try:
                    url = str(
                        resolve_runtime_value(
                            config.get("url", ""),
                            sensitive=False,
                            config=multiplexer.fleet.config,
                        )
                    )
                except Exception as exc:  # omit an unresolvable URL
                    logger.debug(
                        "fleet catalog URL unresolved for %s (%s)",
                        name,
                        type(exc).__name__,
                        exc_info=True,
                    )
            servers[name] = FleetServer(
                prefix=multiplexer.server_prefix(name), url=url.rstrip("/")
            )
        return servers

    return view


__all__ = ["available_tools", "build_toolset", "fleet_catalog_view", "keepalive"]
