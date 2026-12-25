"""An agent made from the template of a connector, checked like every agent (R096).

The engine derives a template from a prompt of the connector's pack. A start reads the
template by its id, takes the pinned prompt and skills by their digest, and holds the run
to the tools that the template names. Nothing of the prompt gives a right: every call is
decided by its own effect, and the guardrails only make this stricter.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from urllib.parse import unquote

from arbora.api.domain.agent_host.agent_refusal import AgentStartRefused
from arbora.builtin_agents.content import with_skill
from arbora.run_origin import in_agent_run
from arbora.security.actor_context import ActorType
from arbora.security.run_limits import RunLimits, tool_name
from arbora.security.run_tool_subset import inside_agent_run

from .library_reads import LibraryReads

__all__ = [
    "TEMPLATE_MODE",
    "TEMPLATE_TOOLS",
    "TemplateAgent",
    "TemplateStarts",
    "is_template_route",
    "require_person",
    "route_of",
]

#: How the route of a run says that it names a template and not an agent of the library.
TEMPLATE_MODE = "template"
#: What the model is given. It finds the tools of the run by search and calls them by name.
TEMPLATE_TOOLS = ("find", "act")
#: Up to so many tools are named in the instructions; more are only found by search.
_NAMED_TOOLS = 40
_CALL = "call "
#: Why the engine says that no agent can be made of a template.
_BLOCKED = {
    "prompt_arguments": "agent_needs_arguments",
    "no_tool": "agent_without_tools",
    "no_skill": "agent_without_skill",
}
_TOOLS_TEXT = """
# Your tools

You reach every tool through `act` with op `fleet.call` and the params `server`, `tool` and
`arguments`. The server is `{connector}`. `find` with an intent lists your tools with their
arguments. {named}
You can call only these tools. A call that needs a person waits until the person answered.
"""


def is_template_route(route: Any) -> bool:
    return getattr(route, "selection_mode", "") == TEMPLATE_MODE


def route_of(metadata: Mapping[str, Any], agent_name: str) -> Any:
    """The agent of a durable run and how its record says that it was chosen."""
    route = metadata.get("a2a_route") or {}
    mode = route.get("selectionMode") or route.get("selection_mode") or ""
    return SimpleNamespace(agent_name=agent_name, selection_mode=str(mode))


def require_person(session: Any) -> None:
    """Refuse a start that no person asked for: a schedule, a service or another agent."""
    actor = getattr(session, "actor", None)
    others = (
        in_agent_run(),
        inside_agent_run(),
        getattr(actor, "delegated", False),
        getattr(actor, "verified_service", False),
    )
    local = getattr(actor, "authority_mode", "") == "none"
    human = getattr(actor, "actor_type", None) is ActorType.HUMAN
    if any(others) or not (local or human):
        raise AgentStartRefused("agent_start_needs_a_person")


@dataclass(frozen=True, slots=True)
class TemplateAgent:
    """What the template says at this moment."""

    digest: str
    instructions: str
    skills: Mapping[str, str]
    limits: RunLimits
    #: What the durable record of the run says about the template.
    record: Mapping[str, Any]


class TemplateStarts:
    """Reads templates of connectors that arbora has proven."""

    def __init__(self, library: LibraryReads) -> None:
        self._library = library
        self.use_check(None)

    def use_check(self, require_connector: Callable[[str], None] | None) -> None:
        """``require_connector`` refuses a connector that is not proven at this moment."""
        self._require_connector = require_connector or _unproven

    async def read(self, template_id: str, tenant: str) -> TemplateAgent:
        op = {"op": "current", "template_id": template_id, "tenant_id": tenant}
        entry = _startable(
            await self._library.ask("AgentTemplate", op, tenant), template_id
        )
        connector = _connector(entry)
        self._require_connector(connector)
        base = entry["base"]
        skills = {
            str(pin["component_id"]): str(pin["definition_digest"])
            for pin in base["skills"]
        }
        parts = [str(base["system_prompt"]["component_id"]), *skills]
        await asyncio.gather(
            *(self._library.require_in_use(part, tenant) for part in parts)
        )
        prompt, *texts = await asyncio.gather(
            *(
                self._library.text(pin, tenant)
                for pin in (base["system_prompt"], *base["skills"])
            )
        )
        conduct = _conduct(base)
        limits = _limits(connector, base["tools"], conduct)
        text = _instructions(prompt, connector, conduct, limits)
        for skill in texts:
            text = with_skill(text, skill)
        return TemplateAgent(
            str(entry["definition_digest"]), text, skills, limits, _record(entry)
        )


def _unproven(_connector: str) -> None:
    raise AgentStartRefused("agent_connector_not_proven")


def _startable(entry: Any, template_id: str) -> Mapping[str, Any]:
    if entry is None:
        raise AgentStartRefused("agent_template_not_found")
    if not isinstance(entry, Mapping) or entry.get("template_id") != template_id:
        raise AgentStartRefused("agent_check_unavailable")
    if entry.get("lifecycle") != "published":
        raise AgentStartRefused("agent_removed")
    blocked = entry.get("blocked")
    if blocked:
        raise AgentStartRefused(_BLOCKED.get(str(blocked), "agent_not_startable"))
    return entry


def _connector(entry: Mapping[str, Any]) -> str:
    origin = entry.get("origin")
    connector = origin.get("connector") if isinstance(origin, Mapping) else None
    if not isinstance(connector, str) or not connector:
        # A template that somebody wrote by hand names no pack that arbora could prove.
        raise AgentStartRefused("agent_connector_not_proven")
    return connector


def _conduct(base: Mapping[str, Any]) -> Mapping[str, Any]:
    runtime = base.get("runtime") or {}
    return dict(runtime.get("conduct") or {})


def _names(conduct: Mapping[str, Any], rule: str) -> list[str]:
    guardrails = conduct.get("guardrails") or {}
    return [str(item) for item in guardrails.get(rule) or ()]


def _limits(
    connector: str, pins: Sequence[Mapping[str, Any]], conduct: Mapping[str, Any]
) -> RunLimits:
    """The tools that the template pins, and its guardrails as far as they name a tool.

    A tool named in a rule needs no pin: a rule about a tool that the agent has not got
    changes nothing.
    """

    def named(rule: str) -> frozenset[str]:
        return frozenset(
            tool_name(connector, item.removeprefix(_CALL).strip())
            for item in _names(conduct, rule)
        )

    tools = frozenset(tool_name(connector, _last_part(pin)) for pin in pins)
    if not tools:
        raise AgentStartRefused("agent_without_tools")
    return RunLimits(tools, named("never") & tools, named("approval_required") & tools)


def _last_part(pin: Mapping[str, Any]) -> str:
    """The name of the tool of ``mcp:<connector>/tool/<name>``."""
    return unquote(str(pin["component_id"]).rsplit("/", 1)[-1])


def _prompt_text(document: str) -> str:
    """The directive of the prompt document, after the role and the goal of its agent."""
    try:
        held = json.loads(document)
        identity = held.get("identity") or {}
        directive = held["instructions"]["core_directive"]
    except (AttributeError, KeyError, TypeError, ValueError):
        raise AgentStartRefused("agent_without_instructions") from None
    if not isinstance(directive, str) or not directive.strip():
        raise AgentStartRefused("agent_without_instructions")
    lines = [
        f"{word}: {identity[key]}"
        for word, key in (("Role", "role"), ("Goal", "goal"))
        if identity.get(key)
    ]
    return "\n\n".join(["\n".join(lines), directive.strip()]).strip()


def _instructions(
    document: str, connector: str, conduct: Mapping[str, Any], limits: RunLimits
) -> str:
    tools = sorted(name.partition("/")[2] for name in limits.tools or ())
    named = (
        f"They are: {', '.join(tools)}."
        if len(tools) <= _NAMED_TOOLS
        else f"There are {len(tools)} of them, so search for the one you need."
    )
    parts = [
        _prompt_text(document),
        _TOOLS_TEXT.format(connector=connector, named=named).strip(),
        _listed("What you never do", _names(conduct, "never")),
        _listed("What needs a person first", _names(conduct, "approval_required")),
        _listed("What you deliver", [str(i) for i in conduct.get("outputs") or ()]),
    ]
    return "\n\n".join(part for part in parts if part)


def _listed(title: str, items: list[str]) -> str:
    """Items that name no tool; arbora itself holds the run to the ones that do."""
    told = [item for item in items if not item.startswith(_CALL)]
    return "\n".join([f"# {title}", "", *(f"- {item}" for item in told)]) * bool(told)


def _record(entry: Mapping[str, Any]) -> dict[str, Any]:
    base = entry["base"]
    return {
        "template_id": str(entry["template_id"]),
        "entry_revision": entry.get("entry_revision"),
        "definition_digest": str(entry["definition_digest"]),
        "source_digest": str(base.get("source_revision_digest") or ""),
        "missing_tools": list(entry.get("missing_tools") or ())[:_NAMED_TOOLS],
        "missing_skills": list(entry.get("missing_skills") or ())[:_NAMED_TOOLS],
    }
