"""The names and tool grants of the agents the host runs by default."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

__all__ = [
    "FLEET_AGENT_NAME",
    "FLEET_TOOLS",
    "RUN_REQUIRED_SCOPES",
    "TOOL_REQUIRED_SCOPES",
    "WEBUI_AGENT_NAME",
    "preloaded_agent_tools",
]

#: The intent tools through which the fleet agent reaches the multiplexer.
FLEET_TOOLS = ("find", "act")
#: The scopes a hosted intent tool needs, all of which a delegation must carry for
#: its run to be offered the tool: discovery for ``find``, delegation for ``act``.
TOOL_REQUIRED_SCOPES: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "find": frozenset({"mcp:discover"}),
        "act": frozenset({"mcp:delegate"}),
    }
)
#: The scopes every agent run needs, whatever its agent: it reads and writes its own
#: records in the graph. A caller who lacks one cannot start a run.
RUN_REQUIRED_SCOPES: frozenset[str] = frozenset({"kg:read", "kg:write"})
#: The fleet's default agent: an A2A message or ``agents.run`` that names no
#: ``metadata.agent_name`` runs on it.
FLEET_AGENT_NAME = "arbora"
#: The default profile requested by overstory's orchestrator model.
WEBUI_AGENT_NAME = "webui-assistant"


def preloaded_agent_tools(agent_name: str) -> tuple[str, ...] | None:
    """Select hosted intent tools; caller/session admission remains unchanged."""
    return FLEET_TOOLS if agent_name in {FLEET_AGENT_NAME, WEBUI_AGENT_NAME} else None
