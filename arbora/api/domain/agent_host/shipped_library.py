"""The shipped agents as engine library records (ARBORA-BUILTIN-R003).

arbora's process publishes them once per tenant at start-up: the parts an agent names
(prompt, model profile, tools, skill, ontology), then its library entry, then its A2A
card. Only what the engine does not hold is created. An existing record, published or
retired, belongs to whoever wrote it and is never changed, so an administrator's removal
stays. A start that was interrupted is completed by the next one.
"""

from __future__ import annotations

import asyncio
import copy
import json
import logging
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from types import MappingProxyType
from typing import Any

from arbora.builtin_agents.content import (
    Part,
    ShippedAgent,
    sha256,
    shipped_agents,
    shipped_parts,
)

logger = logging.getLogger(__name__)

#: The action kind of the publication; it runs unattended at the shipped digest only.
PUBLISH_KIND = "agent_library.shipped_agents_publish"
#: The closed list of what one approval may write.
PARTS, ENTRIES, CARDS = TARGETS = (
    "shipped-agents:parts",
    "shipped-agents:entries",
    "shipped-agents:cards",
)
ACTOR_SCOPE = "arbora:shipped"
VERSION = "1"
_POLICY = sha256(b"arbora:shipped-agents")
#: The field of a part in which the engine names the principal that published it.
PUBLISHER = "actor_scope"
#: What the engine writes itself into a part when it is published: who published it, for
#: which purpose and under which policy of the engine. No draft can choose these, so they
#: are not compared with the draft; :func:`published_by` checks the publisher.
STAMPED = frozenset({PUBLISHER, "purpose_id", "policy_digest"})
#: How many records are read or written at the same time.
_AT_ONCE = 8
#: A plain text agent with the engine's own limits. It is sent in full because the engine
#: stores it in full, so the stored entry equals the draft field by field.
RUNTIME: Mapping[str, Any] = MappingProxyType(
    {
        "deps_contract": None,
        "output_contract": None,
        "output_mode": None,
        "output_validator_refs": [],
        "toolset_refs": [],
        "model_settings": {
            "temperature_milli": None,
            "top_p_milli": None,
            "max_output_tokens": None,
            "seed": None,
            "parallel_tool_calls": None,
            "stop_sequences": [],
            "request_timeout_ms": None,
        },
        "retry_policy": {"model_retries": 0, "output_retries": 0},
        "usage_limits": {
            "request_limit": None,
            "input_tokens_limit": None,
            "output_tokens_limit": None,
            "tool_calls_limit": None,
        },
        "prompt_mode": None,
    }
)
#: The readiness check, and the one reason that is a decision and not a fault.
HEALTH_PROBE = "shipped_agents"
REMOVED = "an administrator removed it"
BLOCKED = (
    "a part of it is removed, holds content that arbora does not ship or was published "
    "by someone else"
)
#: What a start survives: transport failures and refusals. Anything else is a defect.
_FAULTS = (OSError, ValueError, LookupError, RuntimeError)

#: ``(method, op, idempotency_key)`` as the process, answered with the plain payload.
Send = Callable[[str, dict[str, Any], str | None], Awaitable[Any]]
#: ``(target, draft digests, part digests)`` to the mutation context of the approval.
Approve = Callable[
    [str, Mapping[str, str], Mapping[str, str]], Awaitable[Mapping[str, Any]]
]


def _common(tenant: str, digest: str) -> dict[str, Any]:
    return {
        "tenant_id": tenant,
        "actor_scope": ACTOR_SCOPE,
        "purpose_id": PUBLISH_KIND,
        "policy_digest": _POLICY,
        "source_revision": f"arbora-{VERSION}",
        "source_revision_digest": digest,
        "version": VERSION,
    }


def _component(
    tenant: str, component_id: str, kind: str, digest: str, summary: str
) -> dict[str, Any]:
    return {
        **_common(tenant, digest),
        "component_id": component_id,
        "kind": kind,
        "content_digest": digest,
        "content_ref": None,
        "facts": {"facts": "opaque"},
        "provenance": {"origin": "native"},
        "summary": summary,
        "classification": [],
        "requires": [],
        "declared_capabilities": [],
        "required_capabilities": [],
        "declared_required_capabilities": [],
        "attributes": {},
    }


def part_draft(part: Part, tenant: str) -> dict[str, Any]:
    """The engine component of one shipped part."""
    return _component(tenant, part.component_id, part.kind, part.digest, part.summary)


def card_draft(agent: ShippedAgent, tenant: str) -> dict[str, Any]:
    """The A2A card by which the engine routes to the agent."""
    digest = sha256(json.dumps([agent.agent_id, agent.summary]).encode())
    return _component(tenant, agent.agent_id, "a2a_agent_card", digest, agent.summary)


def entry_draft(
    agent: ShippedAgent, tenant: str, digests: Mapping[str, str]
) -> dict[str, Any]:
    """The library entry; ``digests`` are the ones the engine gave the parts."""

    def pin(part: Part) -> dict[str, str]:
        return {
            "component_id": part.component_id,
            "definition_digest": digests.get(part.component_id, ""),
            "kind": part.kind,
        }

    content = sha256("".join(part.digest for part in agent.parts).encode())
    return {
        **_common(tenant, content),
        "agent_id": agent.agent_id,
        "package_id": f"arbora:{agent.agent_id}",
        "role": agent.role,
        "role_digest": sha256(agent.role.encode()),
        "model_identity": agent.model.name,
        "system_prompt": pin(agent.prompt),
        "model_profile": pin(agent.model),
        "tools": [pin(part) for part in agent.tools],
        "skills": [pin(agent.skill)],
        "ontologies": [pin(agent.ontology)],
        "runtime": copy.deepcopy(dict(RUNTIME)),
        "instantiated_from": None,
    }


def _differences(
    model: Any, draft: Mapping[str, Any], stored: Mapping[str, Any]
) -> list[str]:
    shipped, held = _normal(model, draft), _normal(model, stored)
    return sorted(name for name in shipped if shipped[name] != held[name])


def entry_pins(entry: Mapping[str, Any]) -> tuple[Mapping[str, Any], ...]:
    """Every part a library entry names, each with the digest it is pinned to."""
    return (
        entry["system_prompt"],
        entry["model_profile"],
        *entry["tools"],
        *entry["skills"],
        *entry["ontologies"],
    )


def unapplied_setting(runtime: Any) -> bool:
    """Whether ``runtime`` of an entry sets anything; the engine's empty one sets nothing.

    A limit of 0 is a limit. A contract that does not read as one counts as a setting.
    """
    from medulla.generated.decision import AgentRuntimeContract as Contract

    if runtime is None:
        return False
    try:
        return _normal(Contract, runtime) != _normal(Contract, RUNTIME)
    except (AttributeError, ValueError):
        return True


def _pinned_digests(entry: Mapping[str, Any]) -> dict[str, str]:
    return {
        pin["component_id"]: str(pin["definition_digest"]) for pin in entry_pins(entry)
    }


def _normal(model: Any, record: Mapping[str, Any]) -> dict[str, Any]:
    fields = {k: v for k, v in record.items() if k in model.model_fields}
    return dict(model.model_validate(fields).model_dump(mode="json"))


def entry_differences(
    agent: ShippedAgent, tenant: str, stored: Mapping[str, Any]
) -> list[str]:
    """The fields a writer chooses in which ``stored`` is not the shipped entry."""
    from medulla.generated.decision import AgentLibraryEntryDraft as Draft

    draft = entry_draft(agent, tenant, _pinned_digests(stored))
    return _differences(Draft, draft, stored)


def same_component(draft: Mapping[str, Any], stored: Mapping[str, Any]) -> bool:
    """Whether ``stored`` holds the content of ``draft``; a difference is logged by field.

    The fields of :data:`STAMPED` are the engine's and not compared.
    """
    from medulla.generated.agent_component import AgentComponentDraft as Draft

    changed = [n for n in _differences(Draft, draft, stored) if n not in STAMPED]
    if changed:
        logger.warning("shipped part %s differs in: %s", draft["component_id"], changed)
    return not changed


def published_by(principal: str, stored: Mapping[str, Any]) -> bool:
    """Whether arbora's own process ``principal`` published the part ``stored``.

    The engine stores the SHA-256 of the principal's name. It stays the same over restarts
    and new keys, and changes only when the process gets another identity.
    """
    from arbora.api.contracts.provisioning import opaque_principal

    if principal and stored.get(PUBLISHER) == opaque_principal(principal):
        return True
    logger.warning(
        "shipped part %s was not published by this arbora: %s differs",
        stored.get("component_id"),
        PUBLISHER,
    )
    return False


def draft_digest(draft: Mapping[str, Any]) -> str:
    return sha256(json.dumps(draft, sort_keys=True, separators=(",", ":")).encode())


def matching_digests(
    agent: ShippedAgent, tenant: str, entry: Mapping[str, Any]
) -> dict[str, str] | None:
    """The part digests ``entry`` pins, or ``None`` when it is not the shipped entry."""
    changed = entry_differences(agent, tenant, entry)
    if changed:
        logger.warning("shipped agent %s differs in: %s", agent.agent_id, changed)
        return None
    return _pinned_digests(entry)


def is_shipped_target(target: Any) -> bool:
    return target in TARGETS


def _shipped_part_draft(name: str, tenant: str, _: Mapping[str, str]) -> Any:
    part = shipped_parts().get(name)
    return None if part is None else part_draft(part, tenant)


def _shipped_entry_draft(name: str, tenant: str, digests: Mapping[str, str]) -> Any:
    agent = shipped_agents().get(name)
    if agent is None or not {p.component_id for p in agent.parts} <= set(digests):
        return None
    return entry_draft(agent, tenant, digests)


def _shipped_card_draft(name: str, tenant: str, _: Mapping[str, str]) -> Any:
    agent = shipped_agents().get(name)
    return None if agent is None else card_draft(agent, tenant)


_BUILT = MappingProxyType(
    {
        PARTS: _shipped_part_draft,
        ENTRIES: _shipped_entry_draft,
        CARDS: _shipped_card_draft,
    }
)


def is_shipped_agents(request: Any) -> bool:
    """Whether every record ``request`` writes is one arbora ships.

    Each draft is built again from the installed package and compared with the digest of
    the draft that is sent, so a request can not vouch for its own content.
    """
    build = _BUILT.get(request.target)
    tenant = str(request.params.get("tenant_id") or "")
    drafts = request.params.get("drafts") or {}
    if build is None or not tenant or not drafts:
        return False
    pinned = request.params.get("part_digests") or {}
    built = {name: build(name, tenant, pinned) for name in drafts}
    return all(
        draft is not None and draft_digest(draft) == drafts[name]
        for name, draft in built.items()
    )


class ShippedAgentPublisher:
    """Creates the missing records of one tenant; changes none."""

    def __init__(
        self, send: Send, approve: Approve, tenant: str, principal: str
    ) -> None:
        self._principal = principal
        self._send = send
        self._approve = approve
        self._tenant = tenant
        self._slots = asyncio.Semaphore(_AT_ONCE)

    async def _ask(
        self, method: str, op: dict[str, Any], key: str | None = None
    ) -> Any:
        async with self._slots:
            return await self._send(method, op, key)

    async def _component(self, component_id: str) -> Mapping[str, Any] | None:
        op = {"op": "current", "component_id": component_id, "tenant_id": self._tenant}
        return _head(
            await self._ask("AgentComponent", op), "component_id", component_id
        )

    async def _entry(self, agent_id: str) -> Mapping[str, Any] | None:
        op = {"operation": "current", "agent_id": agent_id, "tenant_id": self._tenant}
        return _head(await self._ask("AgentLibrary", op), "agent_id", agent_id)

    async def _create(
        self,
        target: str,
        drafts: Mapping[str, dict[str, Any]],
        engine_digests: Mapping[str, str] | None = None,
    ) -> dict[str, str]:
        """Create ``drafts`` under one approval of exactly them; the engine's digests."""
        if not drafts:
            return {}
        digests = {name: draft_digest(draft) for name, draft in drafts.items()}
        approved = await self._approve(target, digests, dict(engine_digests or {}))
        entries = target == ENTRIES
        method = "AgentLibrary" if entries else "AgentComponent"
        tag, field = ("operation", "entry") if entries else ("op", "component")

        async def create(name: str, draft: dict[str, Any]) -> str:
            key = f"{target}:{uuid.uuid4().hex}"
            context = {**approved, "expected_revision": 0, "idempotency_key": key}
            request: dict[str, Any] = {"context": context, field: draft}
            if not entries:
                request |= {"body": None, "evaluation_receipt_digest": None}
            answer = await self._ask(method, {tag: "publish", "request": request}, key)
            return str(answer[field]["definition_digest"])

        created = await asyncio.gather(*(create(n, d) for n, d in drafts.items()))
        return dict(zip(drafts, created, strict=True))

    def _usable(self, draft: Mapping[str, Any], head: Mapping[str, Any]) -> bool:
        return (
            head.get("lifecycle") == "published"
            and same_component(draft, head)
            and published_by(self._principal, head)
        )

    async def _parts(self, parts: Mapping[str, Part]) -> dict[str, str]:
        """The engine's digest of every usable part, created where it is missing."""
        heads = await asyncio.gather(*(self._component(name) for name in parts))
        usable: dict[str, str] = {}
        missing: dict[str, dict[str, Any]] = {}
        for (name, part), head in zip(parts.items(), heads, strict=True):
            draft = part_draft(part, self._tenant)
            if head is None:
                missing[name] = draft
            elif self._usable(draft, head):
                usable[name] = str(head["definition_digest"])
        return {**usable, **await self._create(PARTS, missing)}

    async def _entries(self, missing: Sequence[ShippedAgent]) -> list[ShippedAgent]:
        """Create the missing entries whose parts are usable; answers their agents."""
        parts = {part.component_id: part for agent in missing for part in agent.parts}
        digests = await self._parts(parts)
        ready = [
            agent
            for agent in missing
            if all(part.component_id in digests for part in agent.parts)
        ]
        drafts = {a.agent_id: entry_draft(a, self._tenant, digests) for a in ready}
        await self._create(ENTRIES, drafts, digests)
        return ready

    async def _cards(self, routed: Sequence[ShippedAgent]) -> int:
        """Create the missing cards of the agents that may be routed to."""
        held = await asyncio.gather(*(self._component(a.agent_id) for a in routed))
        drafts = {
            agent.agent_id: card_draft(agent, self._tenant)
            for agent, head in zip(routed, held, strict=True)
            if head is None
        }
        await self._create(CARDS, drafts)
        return len(drafts)

    def _state(self, agent: ShippedAgent, head: Mapping[str, Any]) -> str:
        """Why an existing entry can not run, or ``""`` when it is the shipped one."""
        if head.get("lifecycle") != "published":
            return REMOVED
        changed = entry_differences(agent, self._tenant, head)
        if changed:
            return f"its entry differs from the shipped one in: {', '.join(changed)}"
        return ""

    async def _states(self) -> dict[str, str | None]:
        """Per agent: ``None`` without an entry, else why it can not run, or ``""``."""
        agents = shipped_agents()
        heads = await asyncio.gather(*(self._entry(name) for name in agents))
        return {
            agent.agent_id: None if head is None else self._state(agent, head)
            for agent, head in zip(agents.values(), heads, strict=True)
        }

    async def publish(self) -> dict[str, str]:
        """Create what is missing; answers each agent that can not run, with the reason."""
        agents, states = shipped_agents(), await self._states()
        missing = [agents[name] for name, why in states.items() if why is None]
        created = await self._entries(missing)
        # A card routes to its agent, so a removed or changed agent gets none.
        kept = [agents[name] for name, why in states.items() if why == ""]
        cards = await self._cards([*created, *kept])
        logger.info(
            "shipped agents: %d created, %d kept, %d cards created",
            len(created),
            len(kept),
            cards,
        )
        ran = {agent.agent_id for agent in (*created, *kept)}
        return {name: why or BLOCKED for name, why in states.items() if name not in ran}


def _head(answer: Any, name: str, wanted: str) -> Mapping[str, Any] | None:
    """The head record, ``None`` for the engine's null; any other shape is an error."""
    if answer is None:
        return None
    if not isinstance(answer, Mapping) or answer.get(name) != wanted:
        raise ValueError("the engine answered the library with an unknown shape")
    return answer


class ShippedAgentsReport:
    """What the last publication left: the readiness check ``shipped_agents``."""

    def __init__(self) -> None:
        #: Each agent that can not run, with the reason.
        self.failed: Mapping[str, str] = dict.fromkeys(
            shipped_agents(), "arbora has not published it yet"
        )
        self._complete = False

    def owed(self) -> int:
        """How many agents another try can publish; a refused one stays refused."""
        return 0 if self._complete else len(self.failed)

    def record(self, failed: Mapping[str, str], *, complete: bool = True) -> None:
        self.failed, self._complete = dict(failed), complete
        for name, reason in sorted(self.failed.items()):
            level = logging.INFO if reason == REMOVED else logging.ERROR
            logger.log(level, "shipped agent %s can not run: %s", name, reason)

    def probe(self, _session: Any = None) -> dict[str, Any]:
        """Degraded while an agent can not run; one an administrator removed is no fault."""
        faults = {k: v for k, v in sorted(self.failed.items()) if v != REMOVED}
        if not faults:
            return {"name": HEALTH_PROBE, "status": "ok", "detail": dict(self.failed)}
        return {
            "name": HEALTH_PROBE,
            "status": "degraded",
            "reason": "an agent that arbora ships can not run",
            "detail": faults,
        }


async def publish_at_startup(
    publisher: ShippedAgentPublisher,
    report: ShippedAgentsReport,
    *,
    attempts: int = 4,
    initial_delay_s: float = 0.5,
    sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
) -> None:
    """Publish with bounded retry; arbora starts also when it fails, and says so.

    The runs of an agent that is not there refuse with that reason.
    """
    for attempt in range(1, attempts + 1):
        try:
            return report.record(await publisher.publish())
        except _FAULTS as failed:
            logger.warning(
                "shipped agents not published, attempt %d of %d",
                attempt,
                attempts,
                exc_info=True,
            )
            kind = type(failed).__name__
        if attempt < attempts:
            await sleep(initial_delay_s * 2 ** (attempt - 1))
    reason = f"the publication failed ({kind}); the start log holds the cause"
    report.record(dict.fromkeys(shipped_agents(), reason), complete=False)


__all__ = [
    "HEALTH_PROBE",
    "PUBLISH_KIND",
    "REMOVED",
    "TARGETS",
    "ShippedAgentPublisher",
    "ShippedAgentsReport",
    "card_draft",
    "entry_differences",
    "entry_draft",
    "is_shipped_agents",
    "is_shipped_target",
    "matching_digests",
    "part_draft",
    "publish_at_startup",
    "published_by",
    "same_component",
]
