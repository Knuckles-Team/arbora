"""The engine tool ranking behind tool search (ARBORA-OPS-R866).

For a ``query`` search the multiplexer asks the engine ``Decide`` with the
``tool_relevance`` question over the tenant's published tools. The typed
``tool_assignment`` parameter carries the caller's task text, role IRI and context
budget (``agent_role_iri`` and ``context_budget_tokens`` are required by the engine), and
the servers and tools that the caller may use within the filters of the search, so the
engine's best are the best of those. The number of tools bounds nothing here. A
search that names no budget is asked without one. The sealed answer is an advisory
outcome whose scored options are the selected tools, best first; an abstention (an empty
catalog, a budget below the cheapest tool) ranks nothing. Arbora ranks nothing here;
``arbora/fleet/tool_search.py`` says what stands in place of an answer.
"""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any
from urllib.parse import quote, unquote

#: ``send(method, params, tenant)`` reaches the engine as the host service identity.
RankSend = Callable[[str, dict[str, Any], str], Awaitable[Any]]

#: The start of the id of a tool: in the catalog, and in the engine's record of a pack.
_ITEM = "fleet:tool:"
_COMPONENT = "mcp:"
_TOOL = "/tool/"

#: The most tools one ranking request keeps (the engine's ``top_k`` bound).
MAX_RANKED = 50

#: The most servers one question names (the engine's bound on a request).
MAX_ASKED_SERVERS = 1024

#: The budget of a search that names none: the engine's largest number, so that no tool
#: leaves the answer because of the size of its schema.
NO_BUDGET = 2**32 - 1


def _budget(named: int | None) -> int:
    return NO_BUDGET if named is None else named


def _asked_of(servers: Sequence[str], tools: Sequence[str]) -> dict[str, Any]:
    if len(servers) > MAX_ASKED_SERVERS:
        return {}
    return {"servers": list(servers), "tools": [component_id_of(t) for t in tools]}


def order_request(
    tenant: str,
    feature_schema: Mapping[str, Any],
    *,
    query: str,
    role: str | None,
    context_budget_tokens: int | None,
    servers: Sequence[str],
    tools: Sequence[str] = (),
) -> dict[str, Any]:
    """The engine ``DecideRequest`` of one ``tool_relevance`` question.

    More servers than one question names ask the whole catalog; what the caller may not
    use leaves the answer afterwards.
    """
    from medulla.decision_client import tool_assignment_request

    asked = "\0".join((tenant, role or "", query, *servers, "", *tools))
    anchor = hashlib.sha256(asked.encode()).hexdigest()
    return tool_assignment_request(
        tenant,
        f"tool-relevance:{anchor[:32]}",
        feature_schema,
        task_text=query,
        agent_role_iri=role or "",
        top_k=MAX_RANKED,
        context_budget_tokens=_budget(context_budget_tokens),
        **_asked_of(servers, tools),
    )


def component_id_of(item_id: str) -> str:
    """The engine's id ``mcp:<connector>/tool/<escaped name>`` of a catalog tool item."""
    server, _, name = item_id.removeprefix(_ITEM).partition("/")
    # ``quote`` keeps the tilde, which the engine escapes.
    escaped = quote(name, safe="").replace("~", "%7E")
    return f"{_COMPONENT}{server}{_TOOL}{escaped}"


def item_id_of(component_id: str) -> str:
    """The catalog item of an engine tool; an id that no pack import writes is kept."""
    connector, is_tool, name = component_id.removeprefix(_COMPONENT).partition(_TOOL)
    if not is_tool or not component_id.startswith(_COMPONENT):
        return component_id
    return f"{_ITEM}{connector}/{unquote(name)}"


def ordered_tool_ids(record: Mapping[str, Any]) -> list[str]:
    """The selected tools of a sealed record, best first; an abstention ranks none."""
    outcome = record.get("outcome")
    if not isinstance(outcome, Mapping):
        raise ValueError("the engine answered no tool ranking")
    if outcome.get("outcome") == "abstained":
        return []
    scores = outcome.get("scores")
    if outcome.get("outcome") != "advisory" or not isinstance(scores, Sequence):
        raise ValueError("the engine answered no tool ranking")
    return [item_id_of(str(row["option_id"])) for row in scores]


def engine_tool_order(
    send: RankSend,
    *,
    feature_schema: Callable[[str], Mapping[str, Any]],
    principal: Callable[[], str],
) -> Callable[..., Awaitable[Sequence[str]]]:
    """The production ``tool_ranker`` of ``MultiplexerOps`` over engine ``Decide``."""
    from arbora.api.domain.deployment.placement import (
        check_receipt,
        send_decide,
        single_record,
    )

    async def order(
        caller: Any,
        *,
        query: str,
        servers: Sequence[str],
        tools: Sequence[str] = (),
        role: str | None = None,
        context_budget_tokens: int | None = None,
    ) -> Sequence[str]:
        tenant = str(caller.tenant)
        request = order_request(
            tenant,
            feature_schema(tenant),
            query=query,
            role=role,
            context_budget_tokens=context_budget_tokens,
            servers=servers,
            tools=tools,
        )
        record = single_record(await send_decide(send, request, tenant))
        check_receipt(record, request, principal())
        return ordered_tool_ids(record)

    return order


__all__ = [
    "MAX_ASKED_SERVERS",
    "MAX_RANKED",
    "NO_BUDGET",
    "RankSend",
    "component_id_of",
    "engine_tool_order",
    "item_id_of",
    "ordered_tool_ids",
    "order_request",
]
