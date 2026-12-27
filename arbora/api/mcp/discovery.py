"""Caller-filtered operation and fleet discovery for the MCP ``find`` verb."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from typing import Any

from pydantic import BaseModel

from arbora.api.mcp.examples import execute_example, fleet_example, minimal_example
from arbora.api.mcp.op_facts import OpFacts
from arbora.api.mcp.resolve import Descriptor
from arbora.core.call_facts import waited_for
from arbora.ecosystem.nearest import nearest
from arbora.security.run_limits import run_limits

FleetSearch = Callable[..., Awaitable[Sequence[Mapping[str, Any]]]]
FleetCatalog = Callable[..., Awaitable[Mapping[str, Any]]]

#: Retry hint for a caller refused while the fleet comes up (ARBORA-FLEET-R062).
FLEET_RETRY_AFTER_S = 5


def not_ready_detail() -> dict[str, Any]:
    """The typed refusal detail while the fleet gateway is not bound."""

    return {
        "reason": "fleet gateway is not ready",
        "retry_after_s": FLEET_RETRY_AFTER_S,
    }


def out_of_time_detail() -> dict[str, Any]:
    """The refusal of a call whose budget ended; it names what the call waited for."""
    waited = waited_for()
    return not_ready_detail() | ({"reason": waited} if waited else {})


#: The find op that browses one fleet server's catalog (ARBORA-FLEET-R063).
CATALOG_OP = "catalog"


def discovery_budget_s(config: Any) -> float:
    """The interactive fleet discovery budget (``MCP_DYNAMIC_DISCOVERY_TIMEOUT``)."""

    return float(getattr(config, "mcp_dynamic_discovery_timeout", 5.0))


def _fleet_not_ready(exc: BaseException) -> bool:
    """True for the late gateway's refusal before the fleet is bound."""

    return getattr(exc, "code", None) == "UNAVAILABLE"


def _found_in_run(registry: Any) -> Iterable[Any]:
    """The operations that the limits of the asking run hold; outside of a run all."""
    limits = run_limits()
    return (item for item in registry if limits.shows(item.id))


async def visible_ops(
    registry: Any, caller: Any, policy_gate: Any, *, verb: str | None = None
) -> tuple[Any, ...]:
    """Batch caller-scoped PDP decisions in registry order."""

    from arbora.api.policy import PolicyUnavailable, op_resource
    from arbora.api.registry import Surface

    candidates = tuple(
        item
        for item in _found_in_run(registry)
        if Surface.MCP in item.surfaces and (verb is None or item.verb.value == verb)
    )
    try:
        decisions = await policy_gate.visible(
            [op_resource(item) for item in candidates], caller
        )
    except Exception as exc:
        raise PolicyUnavailable("policy decision point unavailable") from exc
    if len(decisions) != len(candidates):
        raise PolicyUnavailable("policy response alignment failed")
    return tuple(
        item
        for item, allowed in zip(candidates, decisions, strict=True)
        if allowed is True
    )


def _schema(model: Any) -> dict[str, Any]:
    if isinstance(model, type) and issubclass(model, BaseModel):
        return model.model_json_schema()
    return {"$ref": model.path} if hasattr(model, "path") else {}


def _free_in_run(op: Any) -> dict[str, str]:
    """When an agent run needs no question for this write; empty when it always asks."""
    return {"free_in_run": op.free_in_run.value} if op.free_in_run else {}


def describe_op(op: Any) -> dict[str, Any]:
    """Expose a complete typed descriptor from a visible registry entry."""

    example = minimal_example(op)
    return {
        "kind": "op",
        "op": op.id,
        "verb": op.verb.value,
        "summary": op.summary,
        "params_schema": _schema(op.params),
        "result_schema": _schema(op.result),
        "scopes": sorted(op.scopes),
        "authorized": True,
        "effect": op.effect.value,
        "confirm": op.confirm.value,
        **_free_in_run(op),
        "stability": op.stability.value,
        "examples": list(op.examples),
        "example": example,
        "example_execute": execute_example(example),
    }


def op_facts(registry: Any) -> OpFacts:
    """The facts of the operations of ``registry``, each worked out at most once."""
    return OpFacts(registry, describe=describe_op, schema=_schema)


def _fleet_examples(server: Any, tool: Any) -> dict[str, Any]:
    """The copyable call for one fleet tool, and its resubmit form."""
    named = isinstance(server, str) and isinstance(tool, str)
    example = fleet_example(server, tool) if named else None
    return {
        "example": example,
        "example_execute": execute_example(example) if example else None,
    }


def _fleet_descriptor(item: Mapping[str, Any]) -> dict[str, Any]:
    """Preserve a fleet result while identifying its dispatch route."""

    return {
        **item,
        "kind": "fleet",
        "verb": "act",
        "op": "fleet.call",
        "authorized": True,
        **_fleet_examples(item.get("server"), item.get("tool")),
    }


def _matching_ops(
    visible: Iterable[Any], op: str | None, domain: Any
) -> tuple[Any, ...]:
    """Filter visible ops to an exact id and, if given, a dotted domain prefix."""

    selected = tuple(item for item in visible if op is None or item.id == op)
    if domain is None:
        return selected
    return tuple(item for item in selected if item.id.startswith(f"{domain}."))


async def _fleet_entries(
    fleet_search: FleetSearch,
    *,
    caller: Any,
    intent: str | None,
    params: Mapping[str, Any] | None,
    budget_s: float,
) -> list[dict[str, Any]]:
    """Run the caller-filtered fleet catalog search for unmatched discovery.

    Bounded by the discovery budget (ARBORA-FLEET-R062): a slow or unbound
    fleet raises :class:`FleetPartial` so the caller keeps its registry
    results and flags the fleet half partial.
    """

    import asyncio

    try:
        fleet = await asyncio.wait_for(
            fleet_search(
                caller=caller,
                query=intent or "",
                context_budget_tokens=(params or {}).get("context_budget_tokens"),
            ),
            timeout=budget_s,
        )
    except TimeoutError as exc:
        raise FleetPartial("timeout") from exc
    except Exception as exc:
        if _fleet_not_ready(exc):
            raise FleetPartial("not_ready") from exc
        raise
    return [_fleet_descriptor(item) for item in fleet]


class FleetPartial(Exception):
    """The fleet half of discovery did not answer; ``reason`` says why."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _fleet_route(item: Mapping[str, Any]) -> Descriptor:
    return Descriptor.from_mapping({**item, "op": item.get("id") or item["op"]})


async def _arranged(
    ops: Sequence[Any],
    fleet: Sequence[Mapping[str, Any]],
    facts: OpFacts,
    *,
    resolver: Any,
    intent: str,
    scope_ref: str | None,
) -> tuple[list[Any], Any]:
    """The best operations and fleet items in the ranking port's order, and its source."""
    by_id: dict[str, Any] = {op.id: op for op in ops}
    routes = [facts.route(op) for op in ops]
    for item in fleet:
        route = _fleet_route(item)
        by_id[route.id] = item
        routes.append(route)
    ranked, sourced = await resolver.arrange_sourced(
        "find", intent, routes, scope_ref=scope_ref, top_k=20
    )
    ids = (item.descriptor.id for item in ranked)
    return [by_id[each] for each in ids if each in by_id], sourced


async def _full(found: Sequence[Any], facts: OpFacts) -> list[dict[str, Any]]:
    """The answer's entries: each operation in full, each fleet item as it is."""
    ops = [item for item in found if not isinstance(item, Mapping)]
    described = {item["op"]: item for item in await facts.described(ops)}
    return [
        dict(item) if isinstance(item, Mapping) else described[item.id]
        for item in found
    ]


def _order_fields(arranged: Any) -> dict[str, Any]:
    """ARBORA-FLEET-R083.5: the order's source, and why the floor answered."""
    if arranged is None:
        return {}
    fields: dict[str, Any] = {"ranking": arranged.source}
    if arranged.source == "floor":
        fields["ranking_reason"] = arranged.reason
    return fields


def _bounded_limit(params: Mapping[str, Any] | None) -> int:
    limit = (params or {}).get("limit", 20)
    return max(1, min(limit, 100)) if isinstance(limit, int) else 20


async def _fleet_part(
    fleet_search: FleetSearch | None, op: str | None, **wanted: Any
) -> tuple[list[dict[str, Any]], str | None]:
    """The fleet items of a search, and why there are not all of them."""
    if op is not None or fleet_search is None:
        return [], None
    try:
        return await _fleet_entries(fleet_search, **wanted), None
    except FleetPartial as exc:
        return [], exc.reason


def _near_fields(
    op: str | None, found: Sequence[Any], visible: Iterable[Any]
) -> dict[str, Any]:
    """The operations like one that is asked by name and does not exist."""
    if op is None or found:
        return {}
    return {"nearest": nearest(op, (one.id for one in visible))}


async def find_visible(
    *,
    registry: Any,
    caller: Any,
    policy_gate: Any,
    resolver: Any,
    fleet_search: FleetSearch | None,
    budget_s: float,
    fleet_catalog: FleetCatalog | None = None,
    intent: str | None = None,
    op: str | None = None,
    params: Mapping[str, Any] | None = None,
    scope_ref: str | None = None,
    facts: OpFacts | None = None,
) -> dict[str, Any]:
    """Search only the caller's authorized operations and fleet items.

    ``fleet_search`` must apply its own scope, principal and Eunomia filter;
    unchecked child catalog rows are never accepted by this API.
    """

    if op == CATALOG_OP and registry.get(op) is None:
        return await _fleet_catalog(fleet_catalog, caller, params, registry)
    visible = await visible_ops(registry, caller, policy_gate)
    selected = _matching_ops(visible, op, (params or {}).get("domain"))
    facts = facts or op_facts(registry)
    found: list[Any] = list(selected)
    arranged = None
    fleet, partial = await _fleet_part(
        fleet_search, op, caller=caller, intent=intent, params=params, budget_s=budget_s
    )
    if intent and op is None:
        found, arranged = await _arranged(
            selected,
            fleet,
            facts,
            resolver=resolver,
            intent=intent,
            scope_ref=scope_ref,
        )
    else:
        found.extend(fleet)
    answer: dict[str, Any] = {
        "items": await _full(found[: _bounded_limit(params)], facts),
        "registry_digest": registry.digest,
        "next_cursor": None,
    }
    answer.update(_order_fields(arranged) | _near_fields(op, found, visible))
    if partial is not None:
        answer["fleet_partial"] = True
        answer["fleet"] = partial
    return answer


async def _fleet_catalog(
    fleet_catalog: FleetCatalog | None,
    caller: Any,
    params: Mapping[str, Any] | None,
    registry: Any,
) -> dict[str, Any]:
    """``find(op="catalog")``: one server's catalog from the multiplexer handler."""

    from arbora.api.invoke.pipeline import OperationRefused

    if fleet_catalog is None:
        raise OperationRefused("UNAVAILABLE", not_ready_detail())
    server = str((params or {}).get("server") or "")[:128]
    include_tools = bool((params or {}).get("include_tools", True))
    from arbora.core.fleet_errors import FleetServerNotFound

    try:
        catalog = await fleet_catalog(
            caller=caller, server=server, include_tools=include_tools
        )
    except FleetServerNotFound as missing:
        raise OperationRefused(
            "NOT_FOUND",
            {"server": missing.server, "pack_status": missing.pack_status},
        ) from None
    return {"catalog": dict(catalog), "registry_digest": registry.digest}
