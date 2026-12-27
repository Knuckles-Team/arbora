"""arbora registers itself as the agent harness's host at startup.

CONCEPT:ARBORA-HOST.harness.host-bindings

The harness (``meristem``) never serves tools or parses the fleet
catalog. Its ``HostPorts`` record fails closed until arbora builds these
bindings (``arbora.mcp_server.harness_ports.build_host_ports``):

* a **native toolset provider** that binds a caller-granted subset of
  arbora's own served operations for one in-process delegation, dispatched
  through the governed ``_execute_tool`` path (no self-HTTP);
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
import logging
from collections.abc import Callable, Mapping
from functools import partial
from typing import Any

from arbora.core.run_bounds import configured
from arbora.mcp_server.host_caches import ToolTable
from arbora.mcp_server.native_knowledge_tools import (
    KNOWLEDGE_TOOL_NAMES,
    build_run_toolset,
)

logger = logging.getLogger(__name__)


def _runtime() -> Any:
    from arbora.mcp_server import runtime

    return runtime


def available_tools(tools: ToolTable) -> tuple[str, ...]:
    """The tool names a run may ask for: the intent tools and the knowledge tools."""
    names = tools.verbs.keys() | set(KNOWLEDGE_TOOL_NAMES)
    return tuple(sorted(names))


def build_toolset(
    tools: ToolTable,
    tool_names: list[str],
    toolset_id: str,
    emit: Callable[[dict[str, Any]], None],
) -> Any:
    """One in-process native toolset; ``emit`` receives each served intent call event."""
    return build_run_toolset(
        list(tool_names),
        toolset_id,
        lambda served: _runtime().build_native_arbora_toolset(
            served, tools, toolset_id=toolset_id, emit=emit
        ),
        lambda run_id: partial(_call_intent, tools, run_id, emit),
    )


async def _call_intent(
    tools: ToolTable,
    run_id: str,
    emit: Callable[[dict[str, Any]], None],
    verb_name: str,
    kwargs: dict[str, Any],
) -> Any:
    """One served intent call for a run, recorded as the run's ``tool_call`` event."""
    verb = tools.verbs.get(verb_name)
    if verb is None:
        raise RuntimeError("requested native Arbora tool is unavailable")
    return await _runtime()._call_native_intent(
        verb_name,
        verb,
        run_id,
        kwargs,
        emit,
        bounds=configured(tools.authority.config),
    )


def intent_call(
    tools: ToolTable, emit: Callable[[dict[str, Any]], None]
) -> Callable[[str, str, dict[str, Any]], Any]:
    """``call(run id, verb, arguments)``: one governed intent call of a run."""

    async def call(run_id: str, verb_name: str, kwargs: dict[str, Any]) -> Any:
        return await _call_intent(tools, run_id, emit, verb_name, kwargs)

    return call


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
        from arbora.fleet.child_transport import admitted_inputs, resolve_runtime_value
        from arbora.fleet.server_class import ServerClass

        servers: dict[str, FleetServer] = {}
        for name, config in dict(multiplexer.load_catalog()).items():
            if not isinstance(name, str) or not name.strip():
                continue
            url = ""
            if isinstance(config, dict) and config.get("url"):
                try:
                    url = str(
                        resolve_runtime_value(
                            admitted_inputs(config, ServerClass.PENDING)["url"],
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
