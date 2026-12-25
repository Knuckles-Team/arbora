"""The one check every agent run passes before its model is called (ARBORA-OPS-R872).

The check reads the agent's stored library entry as arbora's process, in the tenant of the
verified run, and answers what the run may use: its instructions and its tool names. It is
the only source of both, so a run that did not pass it has neither. It runs before the
first write of a run, and again directly before the model call of every attempt; the
second time the entry must still be the one the run was admitted with.
"""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from arbora.api.domain.agent_host.agent_refusal import AgentStartRefused
from arbora.api.domain.agent_host.shipped_library import (
    entry_pins,
    matching_digests,
    part_draft,
    published_by,
    same_component,
    unapplied_setting,
)
from arbora.builtin_agents.content import (
    Part,
    ShippedAgent,
    sha256,
    shipped_agents,
    shipped_parts,
    with_skill,
)

__all__ = [
    "DEFINITION_KEY",
    "AgentStartRefused",
    "AgentStarts",
    "CheckedAgent",
]

#: The key of the durable run record that names the definition the run was admitted with.
DEFINITION_KEY = "a2a_agent_definition"
#: How many definitions are remembered as compared; a digest never changes its meaning.
_REMEMBERED = 256

#: ``(method, params, tenant)`` as arbora's process.
Send = Callable[[str, dict[str, Any], str], Awaitable[Any]]


logger = logging.getLogger(__name__)


def _log_failed(asked: str, failed: Exception) -> None:
    """The person reads that the check did not run; the operator reads why, by code."""
    code = getattr(failed, "code", None) or type(failed).__name__
    logger.warning("an agent was not started: %s did not answer (%s)", asked, code)


@dataclass(frozen=True, slots=True)
class CheckedAgent:
    """What one checked agent runs with. Only :class:`AgentStarts` builds one."""

    name: str
    definition_digest: str
    instructions: str = field(repr=False)
    tools: tuple[str, ...]
    #: The component id and the digest of every skill in the instructions.
    skills: Mapping[str, str]


class AgentStarts:
    """Checks agents against the engine library; unbound, it refuses every run."""

    def __init__(
        self, send: Send | None = None, principal: Callable[[], str] | None = None
    ) -> None:
        self.bind(send, principal)
        self._same: OrderedDict[tuple[str, str, str], None] = OrderedDict()

    def bind(
        self,
        send: Send | None,
        principal: Callable[[], str] | None,
        being_set_up: Callable[[], bool] = bool,
    ) -> None:
        """``principal`` names the process that publishes the shipped agents.

        ``being_set_up`` says whether that process still publishes them.
        """
        self._send = send
        self._principal = principal or str
        self._being_set_up = being_set_up

    async def require_worker(self, caller: str, work_engine: Any = None) -> None:
        """Refuse a run that arbora could accept but not work on.

        Arbora's process works on a run only when the engine itself says who submitted
        it. With an engine that does not, only the process's own runs may start. The
        refusal comes before the first write, so no accepted run waits for a worker.
        """
        process = self._checked_principal()
        works = getattr(work_engine, "works_for_caller", lambda: caller == process)
        try:
            able = await asyncio.to_thread(works)
        except Exception as failed:
            _log_failed("operations of the engine", failed)
            raise AgentStartRefused("agent_check_unavailable") from failed
        if not able:
            raise AgentStartRefused("person_runs_not_available")

    def _checked_principal(self) -> str:
        """The principal of arbora's process, or a refusal while it is not known."""
        process = self._principal()
        if not process:
            raise AgentStartRefused("agent_check_unavailable")
        return process

    async def check(
        self,
        name: str,
        tenant: str,
        *,
        asked: Any = None,
        admitted: str | None = None,
    ) -> CheckedAgent:
        """The agent ``name`` as it may run now, or :class:`AgentStartRefused`.

        ``asked`` is the name the request carried, if any. ``admitted`` is the
        definition digest of the run record, for a run that is about to start.
        """
        if str(asked or "").strip() not in ("", name):
            raise AgentStartRefused("agent_routed_elsewhere")
        shipped = shipped_agents().get(name)
        if shipped is None and name.strip().casefold() in shipped_agents():
            raise AgentStartRefused("agent_name_not_exact")
        entry = await self._entry(name, tenant, reserved=shipped is not None)
        digest = str(entry.get("definition_digest") or "")
        if admitted is not None and digest != admitted:
            raise AgentStartRefused("agent_moved")
        await self._require_parts_in_use(entry, tenant)
        if shipped is not None:
            await self._require_shipped(shipped, entry, tenant)
            return CheckedAgent(
                name,
                digest,
                shipped.instructions(),
                shipped.tool_names,
                _skills(entry),
            )
        return await self._saved(name, digest, entry, tenant)

    async def _ask(self, method: str, op: dict[str, Any], tenant: str) -> Any:
        if self._send is None or not tenant:
            raise AgentStartRefused("agent_check_unavailable")
        try:
            return await self._send(method, {"op": op}, tenant)
        except Exception as failed:
            _log_failed(method, failed)
            raise AgentStartRefused("agent_check_unavailable") from failed

    def _absent(self, reserved: bool) -> str:
        """Why the library holds no entry of this name."""
        if not reserved:
            return "agent_not_found"
        return "agent_being_set_up" if self._being_set_up() else "agent_not_set_up"

    async def _entry(
        self, name: str, tenant: str, *, reserved: bool
    ) -> Mapping[str, Any]:
        op = {"operation": "current", "agent_id": name, "tenant_id": tenant}
        entry = await self._ask("AgentLibrary", op, tenant)
        if entry is None:
            raise AgentStartRefused(self._absent(reserved))
        if not isinstance(entry, Mapping) or entry.get("agent_id") != name:
            raise AgentStartRefused("agent_check_unavailable")
        if entry.get("lifecycle") != "published":
            raise AgentStartRefused("agent_removed")
        return entry

    async def _require_parts_in_use(
        self, entry: Mapping[str, Any], tenant: str
    ) -> None:
        """Every part the entry names is still published; asked anew at every check."""

        async def head(component_id: str) -> Any:
            op = {"op": "current", "component_id": component_id, "tenant_id": tenant}
            return await self._ask("AgentComponent", op, tenant)

        names = sorted({str(pin["component_id"]) for pin in entry_pins(entry)})
        for name, part in zip(
            names, await asyncio.gather(*map(head, names)), strict=True
        ):
            if not isinstance(part, Mapping) or part.get("component_id") != name:
                raise AgentStartRefused("agent_check_unavailable")
            if part.get("lifecycle") != "published":
                raise AgentStartRefused("agent_part_removed")

    async def _pinned(self, pin: Mapping[str, Any], tenant: str) -> Mapping[str, Any]:
        """The component revision a pin names, by its digest and not by its head."""
        op = {
            "op": "history",
            "component_id": pin["component_id"],
            "tenant_id": tenant,
        }
        rows = await self._ask("AgentComponent", op, tenant)
        for row in rows if isinstance(rows, list) else ():
            if row.get("definition_digest") == pin["definition_digest"]:
                return dict(row)
        raise AgentStartRefused("agent_check_unavailable")

    async def _require_shipped(
        self, agent: ShippedAgent, entry: Mapping[str, Any], tenant: str
    ) -> None:
        """Entry and parts hold exactly the content of the installed package."""
        seen = (tenant, agent.agent_id, str(entry["definition_digest"]))
        if seen in self._same:
            self._same.move_to_end(seen)
            return
        digests = matching_digests(agent, tenant, entry)
        if digests is None:
            raise AgentStartRefused("agent_changed")
        for part in agent.parts:
            pin = {
                "component_id": part.component_id,
                "definition_digest": digests[part.component_id],
            }
            stored = await self._pinned(pin, tenant)
            if not same_component(part_draft(part, tenant), stored):
                raise AgentStartRefused("agent_changed")
            if not published_by(self._principal(), stored):
                raise AgentStartRefused("agent_not_published_here")
        self._same[seen] = None
        while len(self._same) > _REMEMBERED:
            self._same.popitem(last=False)

    async def _shipped_part(
        self, kind: str, pin: Mapping[str, Any], tenant: str
    ) -> Part | None:
        """The shipped part of ``kind`` that ``pin`` names, or ``None`` for any other."""
        part = shipped_parts().get(pin["component_id"])
        if part is None or part.kind != kind:
            return None
        stored = await self._pinned(pin, tenant)
        same = same_component(part_draft(part, tenant), stored)
        return part if same and published_by(self._principal(), stored) else None

    async def _saved(
        self, name: str, digest: str, entry: Mapping[str, Any], tenant: str
    ) -> CheckedAgent:
        """An agent a person saved: its own prompt, shipped skills and offered tools.

        A run applies nothing else of the entry, so an entry that asks for more is refused
        instead of running without it.
        """
        await self._require_applied(entry, tenant)
        tools = await self._only_shipped(
            "tool", entry.get("tools"), tenant, "agent_tool_not_offered"
        )
        skills = await self._only_shipped(
            "skill", entry.get("skills"), tenant, "agent_skill_not_allowed"
        )
        if not skills:
            raise AgentStartRefused("agent_without_skill")
        text = await self._prompt(entry["system_prompt"], tenant)
        for skill in skills:
            text = with_skill(text, skill.content.decode())
        names = tuple(tool.name for tool in tools)
        return CheckedAgent(name, digest, text, names, _skills(entry))

    async def _require_applied(self, entry: Mapping[str, Any], tenant: str) -> None:
        """Refuse an entry with a setting, model or ontology that a run leaves out."""
        if unapplied_setting(entry.get("runtime")):
            raise AgentStartRefused("agent_runtime_not_applied")
        model = await self._shipped_part(
            "model_profile", entry["model_profile"], tenant
        )
        if model is None or entry.get("model_identity") != model.name:
            raise AgentStartRefused("agent_model_not_applied")
        await self._only_shipped(
            "ontology", entry.get("ontologies"), tenant, "agent_ontology_not_applied"
        )

    async def _only_shipped(
        self, kind: str, pins: Any, tenant: str, reason: str
    ) -> list[Part]:
        """The shipped parts that ``pins`` name; any other pin refuses with ``reason``."""
        parts = []
        for pin in pins or ():
            part = await self._shipped_part(kind, pin, tenant)
            if part is None:
                raise AgentStartRefused(reason)
            parts.append(part)
        return parts

    async def _prompt(self, pin: Mapping[str, Any], tenant: str) -> str:
        """The prompt text of a saved agent, compared with the digest of its record."""
        shipped = await self._shipped_part("system_prompt", pin, tenant)
        if shipped is not None:
            return shipped.content.decode()
        stored = await self._pinned(pin, tenant)
        op = {
            "op": "content",
            "request": {
                "tenant_id": tenant,
                "component_id": pin["component_id"],
                "entry_revision": stored["entry_revision"],
            },
        }
        answer = await self._ask("AgentComponent", op, tenant)
        body = answer.get("body") if isinstance(answer, Mapping) else None
        data = bytes(body or b"")
        if not data.strip() or sha256(data) != stored.get("content_digest"):
            raise AgentStartRefused("agent_without_instructions")
        return data.decode("utf-8", errors="strict")


def _skills(entry: Mapping[str, Any]) -> Mapping[str, str]:
    pins = entry.get("skills") or ()
    return MappingProxyType(
        {pin["component_id"]: str(pin["definition_digest"]) for pin in pins}
    )
