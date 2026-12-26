"""The names and tool grants of the agents the host runs by default."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from types import MappingProxyType
from typing import Any

__all__ = [
    "BROADER_THAN_OWN_WORK",
    "FLEET_AGENT_NAME",
    "OWN_WORK_SCOPE",
    "PUBLIC_CARD_PATHS",
    "RUN_REQUIRED_SCOPES",
    "SHARED_WRITE_SCOPE",
    "TOOL_REQUIRED_SCOPES",
    "WEBUI_AGENT_NAME",
    "named_agent",
    "named_start",
    "named_template",
    "with_own_work",
]

#: Where anybody reads the public Agent Card, before a sign-in (ARBORA-A2A-R014).
PUBLIC_CARD_PATHS = frozenset(
    {"/.well-known/agent-card.json", "/a2a/.well-known/agent-card.json"}
)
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
#: The right to stop, pause and resume the runs of everybody.
EVERY_RUN_SCOPE = "ops:admin"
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
_OTHER_TEMPLATE_KEYS = ("agentTemplate", "template", "templateId", "template_id")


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
    return _only_name(metadata, "agent_name", _OTHER_NAME_KEYS)


def named_template(metadata: Mapping[str, Any]) -> str:
    """The connector's template a message names in ``agent_template``; empty for none.

    A message that names both an agent and a template is refused: it does not say which
    of the two should run.
    """
    name = _only_name(metadata, "agent_template", _OTHER_TEMPLATE_KEYS)
    if name and named_agent(metadata):
        raise ValueError("a message names an agent or a template, not both")
    return name


def _only_name(metadata: Mapping[str, Any], key: str, others: tuple[str, ...]) -> str:
    name = str(metadata.get(key) or "").strip()
    named = {str(metadata.get(other) or "").strip() for other in others}
    if named - {"", name}:
        raise ValueError(f"a message names its agent in metadata.{key}")
    return name


def named_start(metadata: Mapping[str, Any]) -> tuple[str, str]:
    """The agent or the template that a start names, and how it was chosen.

    A template is one entry of the engine, so there is nothing to decide between.

    Raises:
        ValueError: the start names both, or uses another spelling.
    """
    named = (
        (named_template(metadata), "template"),
        (named_agent(metadata), "named-agent"),
        (FLEET_AGENT_NAME, "default-agent"),
    )
    return next((str(name), mode) for name, mode in named if name)
