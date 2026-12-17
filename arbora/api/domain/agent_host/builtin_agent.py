"""Per-tenant registration of the built-in catalog (ARBORA-BUILTIN-R002).

The host composes one :class:`BuiltinAgentRegistrar`; a run that names a
built-in agent ensures that agent's ``AgentLibrary`` entry for the verified
caller's tenant through the served library operations, once, and a repeat
writes nothing. An existing entry belongs to the operator and is never
rewritten; a ``NOT_FOUND`` refusal is the only refusal treated as ``create``.
The entry mirrors ``DefaultAgentDefinition.item()`` with the builtin role and
purpose, so the run gate reads it like any agent's record.

The registrar lives in the ``api`` unit beside ``default_agent``; the catalog
package it registers stays data-only (ARBORA-BUILTIN-R001).
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.builtin_agents.catalog import BUILTIN_AGENTS, BuiltinAgentSpec

#: The scope and purpose the builtin agents' library entries are published under.
ACTOR_SCOPE = "arbora:builtin"
PURPOSE_ID = "builtin.catalog"
ROLE = "builtin-agent"
MODEL_IDENTITY = "builtin-default"
VERSION = "1"


def _digest(*parts: Any) -> str:
    text = json.dumps(parts, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _dependency(component_id: str, kind: str, *content: Any) -> dict[str, str]:
    return {
        "component_id": component_id,
        "definition_digest": _digest(component_id, kind, *content),
        "kind": kind,
    }


class BuiltinAgentRegistrar:
    """Registers the catalog's definitions for each tenant that runs on them."""

    def __init__(self, agents: tuple[BuiltinAgentSpec, ...] = BUILTIN_AGENTS) -> None:
        self._agents = {spec.agent_id: spec for spec in agents}

    def item(self, agent_id: str) -> dict[str, Any]:
        """The library entry draft body, minus the tenant the engine write stamps."""
        spec = self._agents[agent_id]
        content = (spec.agent_id, spec.tier, spec.prompt, MODEL_IDENTITY)
        return {
            "actor_scope": ACTOR_SCOPE,
            "agent_id": spec.agent_id,
            "model_identity": MODEL_IDENTITY,
            "model_profile": _dependency(
                f"model-profile:{MODEL_IDENTITY}", "model_profile", *content
            ),
            "ontologies": [],
            "package_id": f"arbora:{spec.agent_id}",
            "policy_digest": _digest("policy", *content),
            "purpose_id": PURPOSE_ID,
            "role": ROLE,
            "role_digest": _digest("role", ROLE),
            "skills": [],
            "source_revision": VERSION,
            "source_revision_digest": _digest("source", *content),
            "system_prompt": _dependency(
                f"prompt:{spec.prompt}", "system_prompt", *content
            ),
            "tools": [],
            "version": VERSION,
        }

    async def _ensure_one(self, context: Any, agent_id: str) -> str:
        # ARBORA-BUILTIN-R017: an agent is registered only while it is offered.
        if not self._offered(context, agent_id):
            return "unchanged"
        return await self._ensure_published(context, agent_id)

    def _offered(self, context: Any, agent_id: str) -> bool:
        from arbora.core.builtin_offering import offerings

        declarations = context.services.get("fleet_declarations")
        return offerings((self._agents[agent_id],), declarations)[agent_id].offered

    async def _ensure_published(self, context: Any, agent_id: str) -> str:
        from arbora.api.ops.agent_library import current_entry, publish_entry

        try:
            await current_entry(context, agent_id)
        except OperationRefused as refused:
            if refused.code != "NOT_FOUND":
                raise
            await publish_entry(context, self.item(agent_id))
            return "created"
        return "unchanged"

    async def ensure(self, context: Any, agent_id: str | None = None) -> str:
        """``created`` when an entry was published, else ``unchanged``.

        Without an ``agent_id`` every catalog agent is ensured, once per
        tenant. An id outside the catalog is a no-op: the engine is queried
        nothing and an unknown name stays the engine's own refusal at the run
        gate. A non-``NOT_FOUND`` refusal propagates unchanged.
        """
        if agent_id is not None:
            if agent_id not in self._agents:
                return "unchanged"
            return await self._ensure_one(context, agent_id)
        outcomes = [await self._ensure_one(context, aid) for aid in self._agents]
        return "created" if "created" in outcomes else "unchanged"


__all__ = ["BuiltinAgentRegistrar"]
