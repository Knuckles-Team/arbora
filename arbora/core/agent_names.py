"""The names and tool grants of the agents the host runs by default."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from types import MappingProxyType
from typing import Any

__all__ = [
    "BROADER_THAN_OWN_WORK",
    "FLEET_AGENT_NAME",
    "OWN_WORK_SCOPE",
    "RUN_REQUIRED_SCOPES",
    "SHARED_WRITE_SCOPE",
    "TOOL_REQUIRED_SCOPES",
    "WEBUI_AGENT_NAME",
    "named_agent",
    "with_own_work",
]

#: The intent tools through which the fleet agent reaches the multiplexer.
FLEET_TOOLS = ("find", "act")
#: The scopes a hosted intent tool needs, all of which a delegation must carry for
#: its run to be offered the tool: discovery for ``find``, delegation for ``act``,
#: reading for ``ask``.
TOOL_REQUIRED_SCOPES: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "find": frozenset({"mcp:discover"}),
        "act": frozenset({"mcp:delegate"}),
        "ask": frozenset({"kg:read"}),
    }
)
#: The right to work on one's own tasks: to start a run, answer it, and stop it.
OWN_WORK_SCOPE = "work:write"
_OWN_WORK = frozenset({OWN_WORK_SCOPE, "work:submit"})
#: The scopes every agent run needs, whatever its agent: it reads, and it submits and
#: changes the person's own work items. A caller who lacks one cannot start a run.
RUN_REQUIRED_SCOPES: frozenset[str] = frozenset({"kg:read", *_OWN_WORK})
#: Changes data that people share. A run holds it only when its caller does.
SHARED_WRITE_SCOPE = "kg:write"
#: The broader rights into which the engine counts the work on one's own tasks.
BROADER_THAN_OWN_WORK = frozenset({SHARED_WRITE_SCOPE, "kg:admin"})
#: The fleet's default agent: an A2A message or ``agents.run`` that names no
#: ``metadata.agent_name`` runs on it.
FLEET_AGENT_NAME = "arbora"
#: The default profile requested by overstory's orchestrator model.
WEBUI_AGENT_NAME = "webui-assistant"


#: Keys that look as if they named the agent. Nothing reads them.
_OTHER_NAME_KEYS = ("agentName", "agentId", "agent", "agent_id")


def with_own_work(scopes: Collection[str]) -> frozenset[str]:
    """``scopes`` with the rights to one's own tasks where a broader right holds them.

    Only for a check, never for what a token, a session or a delegation states.
    """
    held = frozenset(scopes)
    return held if held.isdisjoint(BROADER_THAN_OWN_WORK) else held | _OWN_WORK


def named_agent(metadata: Mapping[str, Any]) -> str:
    """The agent a message names in ``agent_name``; empty when it names none.

    A message that names another agent, or its only one, under a key that nothing reads
    is refused: no agent may ever run in place of the one a caller named.
    """
    name = str(metadata.get("agent_name") or "").strip()
    others = {str(metadata.get(key) or "").strip() for key in _OTHER_NAME_KEYS}
    if others - {"", name}:
        raise ValueError("a message names its agent in metadata.agent_name")
    return name
