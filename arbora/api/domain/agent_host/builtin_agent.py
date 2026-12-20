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
from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Protocol

from arbora.api.invoke.pipeline import OperationRefused
from arbora.builtin_agents.catalog import BUILTIN_AGENTS, BuiltinAgentSpec

#: The scope and purpose the builtin agents' library entries are published under.
ACTOR_SCOPE = "arbora:builtin"
PURPOSE_ID = "builtin.catalog"
ROLE = "builtin-agent"
MODEL_IDENTITY = "builtin-default"
VERSION = "1"


BUILTIN_ENTRY_TRANSITION_ILLEGAL = "BUILTIN_ENTRY_TRANSITION_ILLEGAL"
MACHINE = "BuiltinEntry"
#: The namespace and the values of the data that says who retired an entry.
RETIREMENT_NAMESPACE = "builtin-entry"
#: The engine requirement that retires the KV copy: a ``retired_by`` field on the
#: agent library entry. Until it ships the flag lives in the caller's memory.
RETIREMENT_FIELD_ROW = "MEDULLA-AGENT-LIBRARY-RETIRED-BY"
RETIRED_BY_NONE, RETIRED_BY_REGISTRAR, RETIRED_BY_OPERATOR = (
    "none",
    "registrar",
    "operator",
)


class BuiltinEntryState(StrEnum):
    """Where one built-in agent's library entry is; none is terminal."""

    UNPUBLISHED = "Unpublished"
    PUBLISHED = "Published"
    WITHDRAWN = "Withdrawn"
    OPERATOR_RETIRED = "OperatorRetired"


class BuiltinEntryEvent(StrEnum):
    """What happens to one built-in agent's entry."""

    OFFERED = "offered"
    NOT_OFFERED = "not_offered"
    OPERATOR_RETIRE = "operator_retire"
    OPERATOR_EDIT = "operator_edit"


_S, _E = BuiltinEntryState, BuiltinEntryEvent
INITIAL = _S.UNPUBLISHED

#: Every legal (state, event) pair and the state it leads to. ``offered`` on a
#: published entry leaves an operator's edit untouched.
EDGES: Mapping[tuple[BuiltinEntryState, BuiltinEntryEvent], BuiltinEntryState] = (
    MappingProxyType(
        {
            (_S.UNPUBLISHED, _E.OFFERED): _S.PUBLISHED,
            (_S.PUBLISHED, _E.NOT_OFFERED): _S.WITHDRAWN,
            (_S.WITHDRAWN, _E.OFFERED): _S.PUBLISHED,
            (_S.PUBLISHED, _E.OPERATOR_RETIRE): _S.OPERATOR_RETIRED,
            (_S.OPERATOR_RETIRED, _E.OPERATOR_EDIT): _S.PUBLISHED,
            (_S.PUBLISHED, _E.OFFERED): _S.PUBLISHED,
        }
    )
)


class BuiltinEntryTransitionIllegal(OperationRefused):
    """An event the entry's state does not accept; nothing is written."""

    def __init__(self, state: BuiltinEntryState, event: BuiltinEntryEvent) -> None:
        super().__init__(
            BUILTIN_ENTRY_TRANSITION_ILLEGAL,
            {
                "machine": MACHINE,
                "from_state": state.value,
                "event": event.value,
                "reason": "illegal edge",
            },
        )


def transition(state: BuiltinEntryState, event: BuiltinEntryEvent) -> BuiltinEntryState:
    """The state ``event`` leads to from ``state``, or :class:`BuiltinEntryTransitionIllegal`."""
    try:
        return EDGES[(state, event)]
    except KeyError:
        raise BuiltinEntryTransitionIllegal(state, event) from None


def event_for(state: BuiltinEntryState, offered: bool) -> BuiltinEntryEvent | None:
    """The one event an ensure fires, or ``None`` when the entry already stands.

    An operator's retirement stands: the registrar fires nothing from
    ``OperatorRetired``. An entry that is not published has nothing to withdraw.
    """
    if state is _S.OPERATOR_RETIRED:
        return None
    if offered:
        return _E.OFFERED
    return _E.NOT_OFFERED if state is _S.PUBLISHED else None


#: The memory handlers never read their operation argument.
_NO_OP: Any = None


class RetirementLedger(Protocol):
    """The data that says who retired an entry: ``none``, ``registrar`` or ``operator``."""

    async def retired_by(self, context: Any, agent_id: str) -> str: ...

    async def record(self, context: Any, agent_id: str, who: str) -> None: ...


class KvRetirementLedger:
    """The retirement data in the caller's own key-value memory."""

    async def retired_by(self, context: Any, agent_id: str) -> str:
        from arbora.api.ops.memory import handle_memory_read

        answer = await handle_memory_read(
            context, {"namespace": RETIREMENT_NAMESPACE, "key": agent_id}, _NO_OP
        )
        value = answer["value"]
        if not value["found"]:
            return RETIRED_BY_NONE
        return str(value["value"].get("retired_by", RETIRED_BY_NONE))

    async def record(self, context: Any, agent_id: str, who: str) -> None:
        from arbora.api.ops.memory import handle_memory_write

        await handle_memory_write(
            context,
            {
                "namespace": RETIREMENT_NAMESPACE,
                "key": agent_id,
                "value": {"retired_by": who},
            },
            _NO_OP,
        )


def _digest(*parts: Any) -> str:
    text = json.dumps(parts, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _dependency(component_id: str, kind: str, *content: Any) -> dict[str, str]:
    return {
        "component_id": component_id,
        "definition_digest": _digest(component_id, kind, *content),
        "kind": kind,
    }


def _summary(outcomes: list[str]) -> str:
    """The one word an ensure over several agents answers with."""
    return next((o for o in ("created", "withdrawn") if o in outcomes), "unchanged")


class BuiltinAgentRegistrar:
    """Registers the catalog's definitions for each tenant that runs on them."""

    def __init__(
        self,
        agents: tuple[BuiltinAgentSpec, ...] = BUILTIN_AGENTS,
        ledger: RetirementLedger | None = None,
    ) -> None:
        self._agents = {spec.agent_id: spec for spec in agents}
        self._ledger: RetirementLedger = ledger or KvRetirementLedger()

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
        # ARBORA-BUILTIN-R017.1: the entry is one machine. Its state is read from
        # the library head and the retirement data, the offer fires one event,
        # and ``transition`` decides the edge.
        head = await self._head(context, agent_id)
        state = await self._state(context, agent_id, head)
        event = event_for(state, self._offered(context, agent_id))
        if event is None or not self._guard_allows(state, event, head, agent_id):
            return "unchanged"
        arrived = transition(state, event)
        if arrived is _S.WITHDRAWN:
            await self._withdraw(context, agent_id, head)
            return "withdrawn"
        if state is _S.PUBLISHED:
            return "unchanged"
        await self._publish(context, agent_id, head)
        return "created"

    def _guard_allows(
        self,
        state: BuiltinEntryState,
        event: BuiltinEntryEvent,
        head: dict[str, Any] | None,
        agent_id: str,
    ) -> bool:
        """``registrar_owns``: only an entry the registrar published is withdrawn."""
        if (state, event) != (_S.PUBLISHED, _E.NOT_OFFERED):
            return True
        return head is not None and self._published_by_arbora(head, agent_id)

    def _offered(self, context: Any, agent_id: str) -> bool:
        from arbora.core.builtin_offering import offerings

        declarations = context.services.get("fleet_declarations")
        return offerings((self._agents[agent_id],), declarations)[agent_id].offered

    def _published_by_arbora(self, head: dict[str, Any], agent_id: str) -> bool:
        """The head is the entry this registrar published, untouched by an operator."""
        wanted = self.item(agent_id)
        return all(
            head.get(key) == wanted[key]
            for key in ("actor_scope", "purpose_id", "source_revision_digest")
        )

    async def _state(
        self, context: Any, agent_id: str, head: dict[str, Any] | None
    ) -> BuiltinEntryState:
        """The machine state of the entry, from the head and who retired it."""
        if head is None:
            return _S.UNPUBLISHED
        if head.get("lifecycle") != "retired":
            return _S.PUBLISHED
        by = await self._ledger.retired_by(context, agent_id)
        registrar = by == RETIRED_BY_REGISTRAR and self._published_by_arbora(
            head, agent_id
        )
        return _S.WITHDRAWN if registrar else _S.OPERATOR_RETIRED

    async def _head(self, context: Any, agent_id: str) -> dict[str, Any] | None:
        from arbora.api.ops.agent_library import current_entry

        try:
            return await current_entry(context, agent_id)
        except OperationRefused as refused:
            if refused.code != "NOT_FOUND":
                raise
            return None

    async def _withdraw(
        self, context: Any, agent_id: str, head: dict[str, Any] | None
    ) -> None:
        from arbora.api.ops.agent_library import retire_entry

        assert head is not None  # only a published entry is withdrawn
        await self._ledger.record(context, agent_id, RETIRED_BY_REGISTRAR)
        await retire_entry(context, agent_id, expected_revision=head["entry_revision"])

    async def _publish(
        self, context: Any, agent_id: str, head: dict[str, Any] | None
    ) -> None:
        from arbora.api.ops.agent_library import publish_entry

        revision = None if head is None else head["entry_revision"]
        await publish_entry(context, self.item(agent_id), expected_revision=revision)
        if head is not None:
            await self._ledger.record(context, agent_id, RETIRED_BY_NONE)

    async def ensure(self, context: Any, agent_id: str | None = None) -> str:
        """``created`` when an entry was published, ``withdrawn`` when one was
        retired because its last provider went, else ``unchanged``.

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
        return _summary(outcomes)


__all__ = [
    "BUILTIN_ENTRY_TRANSITION_ILLEGAL",
    "EDGES",
    "INITIAL",
    "BuiltinAgentRegistrar",
    "BuiltinEntryEvent",
    "BuiltinEntryState",
    "BuiltinEntryTransitionIllegal",
    "KvRetirementLedger",
    "RetirementLedger",
    "event_for",
    "transition",
]
