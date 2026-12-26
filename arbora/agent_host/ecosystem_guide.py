"""Gathers what the ecosystem operations answer from the places that hold it (R170).

Connectors come from the fleet catalog as this caller sees it, use cases from the served
catalogue, agents from the offered built-in ones. What fits a request is decided where a run
decides it as well: the engine chooses use case and agent (ARBORA-A2A-R045), and ``find``
orders operations and tools. Nothing here ranks, and nothing here is stored.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Any

from arbora.api.ops.ecosystem_guide import BRIEF_OP, LOOKUP_OP
from arbora.core.capability_binding import CAPABILITIES_KEY
from arbora.core.capability_definitions import Sensitivity, sensitivity_of
from arbora.ecosystem.brief import BriefFacts
from arbora.ecosystem.look import Look, within
from arbora.security.session import use_session

__all__ = ["EcosystemGuide", "LateUseCases"]

logger = logging.getLogger(__name__)

#: How many operations a look names beside the tools.
_OPERATIONS = 5
#: How many connectors that are not ready are named.
_NAMED_WAITING = 10


class LateUseCases:
    """The served use cases; bound once the catalogue is loaded and the fleet is there."""

    def __init__(self) -> None:
        self._served: Callable[[], Iterable[Any]] | None = None

    def bind(self, served: Callable[[], Iterable[Any]]) -> None:
        self._served = served

    def cases(self) -> tuple[Any, ...]:
        return () if self._served is None else tuple(self._served())


def _capabilities(declarations: Any, server: str) -> list[str]:
    """The capabilities a connector declares, by the closed list of arbora."""
    declared = declarations.declaration_of(server) if declarations else None
    entries = (declared or {}).get(CAPABILITIES_KEY) or ()
    ids = {
        str(entry.get("id"))
        for entry in entries
        if isinstance(entry, Mapping)
        and sensitivity_of(str(entry.get("id"))) is not Sensitivity.UNCLASSIFIED
    }
    return sorted(ids)


def _reason(fault: BaseException) -> str:
    return str(getattr(fault, "code", "") or type(fault).__name__)


class EcosystemGuide:
    """Reads for one caller; it holds no state of any caller."""

    def __init__(
        self,
        *,
        use_cases: LateUseCases,
        offered_agents: Callable[[], Iterable[str]],
        packages_of: Callable[[Iterable[str]], Iterable[str]],
    ) -> None:
        self._use_cases = use_cases
        self._offered = offered_agents
        self._packages = packages_of

    async def _servers(self, context: Any) -> tuple[list[str], list[str]]:
        """The connectors of which the caller sees a tool, and those that serve none yet."""
        gateway = context.services["fleet_gateway"]
        seen, waiting = await asyncio.gather(
            gateway.tool_set(context.caller), gateway.waiting_servers(context.caller)
        )
        single = {str(tool).partition("/")[0] for tool in seen["tools"]}
        return sorted({*seen["servers"], *single}), list(waiting)

    def _cases_of(self, servers: Iterable[str]) -> dict[str, Any]:
        """The served cases whose every connector the caller can use, by their start id."""
        packages = set(self._packages(servers))
        return {
            f"usecase/{case.id}": case
            for case in self._use_cases.cases()
            if packages.issuperset(case.connector_ids)
        }

    async def facts(self, context: Any) -> BriefFacts:
        missing: dict[str, str] = {}
        servers: list[str] = []
        waiting: list[str] = []
        try:
            servers, waiting = await self._servers(context)
        except Exception as fault:  # noqa: BLE001 - said in the brief instead of a shorter list
            logger.info("the brief has no list of connectors", exc_info=True)
            missing["connectors"] = _reason(fault)
        declarations = context.services.get("fleet_declarations")
        return BriefFacts(
            connectors={name: _capabilities(declarations, name) for name in servers},
            agents=sorted(self._offered()),
            use_cases=sorted(self._cases_of(servers)),
            missing=missing,
            waiting=waiting,
        )

    async def look(
        self, context: Any, request: str, *, tools: int, tokens: int
    ) -> Look:
        missing: dict[str, str] = {}

        async def asked(part: str, answer: Awaitable[Any], nothing: Any) -> Any:
            try:
                return await answer
            except Exception as fault:  # noqa: BLE001 - named in the look, the rest stands
                logger.info("the look has no %s", part, exc_info=True)
                missing[part] = _reason(fault)
                return nothing

        with use_session(context.caller.session):
            (servers, waiting), found, chosen = await asyncio.gather(
                asked("connectors", self._servers(context), ([], [])),
                asked(
                    "tools and operations", self._found(context, request, missing), []
                ),
                asked("use cases and agents", self._chosen(context, request), None),
            )
        if waiting:
            missing["connectors"] = _not_ready(waiting)
        fleet = [_tool(one) for one in found if one.get("kind") == "fleet"]
        ops = [_operation(one) for one in found if _callable_op(one)]
        kept, left = within(fleet, most=tools, tokens=tokens, schema="input_schema")
        named, _ = within(ops, most=_OPERATIONS, tokens=left, schema="params_schema")
        cases = self._cases_of(servers)
        return Look(
            use_cases=_fitting_cases(chosen, cases),
            agents=_fitting_agents(chosen),
            tools=kept,
            operations=named,
            reason="" if chosen is None else chosen.reason,
            missing=missing,
            connectors=len(servers),
        )

    async def _found(
        self, context: Any, request: str, missing: dict[str, str]
    ) -> list[Mapping[str, Any]]:
        """What ``find`` answers this caller; nothing when no entry has anything in common.

        The engine orders by meaning. Where the word search answered in its place, an
        entry counts only when it has half of the words of the request.
        """
        find = context.services["intent_verbs"]["find"]
        answer = await find(intent=request, params={"limit": 40})
        if answer.get("ok") is not True:
            raise RuntimeError(str((answer.get("error") or {}).get("code", "")))
        result = answer["result"]
        if result.get("fleet_partial"):
            missing["connector tools"] = str(result.get("fleet"))[:200]
        items = list(result["items"])
        if result.get("ranking") == "medulla":
            return items
        return [one for one in items if _covers(one, request)]

    async def _chosen(self, context: Any, request: str) -> Any:
        """Who would do the request, as the start of a run decides it; no model is asked."""
        authority = context.services["a2a"].authority
        choice = getattr(authority, "choice", None)
        if choice is None:
            return None
        session = context.caller.session
        return await choice.without_a_model().choose(request, session, authority.agents)


def _not_ready(waiting: list[str]) -> str:
    more = len(waiting) - _NAMED_WAITING
    named = ", ".join(waiting[:_NAMED_WAITING])
    return f"not ready: {named}" + (f" and {more} more" if more > 0 else "")


def _callable_op(item: Mapping[str, Any]) -> bool:
    """Whether the entry is an operation that its own answer explains.

    A raw method of the engine only refers to a schema, and this look is no answer.
    """
    schema = item.get("params_schema") or {}
    return (
        item.get("kind") == "op"
        and "$ref" not in schema
        and item["op"] not in (BRIEF_OP, LOOKUP_OP)
    )


def _covers(item: Mapping[str, Any], request: str) -> bool:
    from arbora.api.mcp.resolve import routing_words

    said = f"{item.get('op', '')} {item.get('name', '')} {item.get('server', '')} "
    said += f"{item.get('summary', '')} {item.get('description', '')}"
    wanted = routing_words(request)
    return bool(wanted) and 2 * len(wanted & routing_words(said)) >= len(wanted)


def _tool(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "server": item.get("server"),
        "tool": item.get("name"),
        "description": item.get("description", ""),
        "input_schema": item.get("input_schema", {}),
    }


def _operation(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "op": item["op"],
        "verb": item["verb"],
        "summary": item.get("summary", ""),
        "params_schema": item.get("params_schema", {}),
    }


def _fitting_cases(chosen: Any, cases: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The use case that the engine chose, when the caller can use its connectors."""
    if chosen is None or chosen.way != "workflow" or chosen.id not in cases:
        return []
    return [{"id": chosen.id, "title": cases[chosen.id].title}]


def _fitting_agents(chosen: Any) -> list[dict[str, Any]]:
    if chosen is None or chosen.way != "agent":
        return []
    return [{"id": one.id} for one in chosen.candidates]
