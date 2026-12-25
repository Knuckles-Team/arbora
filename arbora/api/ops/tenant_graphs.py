"""Tenant graph listing and per-module node counts (ARBORA-OPS-R964, ARBORA-OPS-R965).

Arbora keeps no graph table. The port :class:`TenantGraphStore` is the one place the engine graph
catalog (``ListGraphs``) is read; ``tenants.graphs.list`` pages it and ``tenants.graphs.modules``
asks the engine for the node count by class on one listed graph and groups the classes by the
module that owns them. A graph the caller cannot list is indistinguishable from an unknown one.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import Field, ValidationError

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, bound_service, build_read_op
from arbora.api.ops.engine_calls import engine_send, engine_send_on, unavailable
from arbora.api.registry import OpSpec
from arbora.core.foreign_words import ForeignWords, Unknown

SCOPE = "kg:read"
COUNT_METHOD = "NodeCountBySource"
SCHEMA_METHOD = "GraphSchemaClasses"
UNCLASSIFIED = "unclassified"
_PAGE = 200


class TenantGraphsListParams(Params):
    cursor: str | None = Field(default=None, min_length=1, max_length=2048)
    limit: int = Field(default=50, ge=1, le=100)


class TenantGraphsModulesParams(Params):
    graph_iri: str = Field(min_length=1, max_length=2048)


class Provisioning(Params):
    steps_done: int = Field(ge=0)
    steps_total: int = Field(ge=1)


Lifecycle = Literal["provisioning", "active", "suspended"]


class TenantGraph(Params, ForeignWords):
    foreign = ("lifecycle",)

    tenant_id: str
    graph_iri: str
    commons: bool
    lifecycle: Lifecycle | Unknown
    provisioning: Provisioning | None = None
    objective_state: Literal["within", "degraded", "unknown"] = "unknown"
    host_machine_ids: list[str] = Field(default_factory=list)


class TenantGraphsPage(Params):
    graphs: list[TenantGraph]
    next_cursor: str | None = None


class ModuleCount(Params):
    module: str
    node_count: int = Field(ge=0)


class TenantGraphModules(Params):
    graph_iri: str
    node_count: int = Field(ge=0)
    modules: list[ModuleCount]


class TenantGraphsResult(Params):
    value: TenantGraphsPage


class TenantGraphModulesResult(Params):
    value: TenantGraphModules


@runtime_checkable
class TenantGraphStore(Protocol):
    """The one port the graph operations list through."""

    async def graphs(self, context: Any) -> list[TenantGraph]: ...


def _text(value: Any) -> str:
    return value if isinstance(value, str) else str(getattr(value, "value", value))


#: Lifecycle and provisioning steps by engine materialization phase: two steps, catalog then data.
_PHASES: Mapping[str, tuple[Lifecycle, int | None]] = MappingProxyType(
    {
        "complete": ("active", None),
        "failed": ("suspended", None),
        "catalog_only": ("provisioning", 0),
        "partial": ("provisioning", 1),
    }
)


def _graph(listing: Mapping[str, Any]) -> TenantGraph:
    name = str(listing["name"])
    phase = _text(listing.get("materialization") or "complete")
    lifecycle, done = _PHASES.get(phase, (phase, None))
    if lifecycle == "active" and not listing.get("valid", True):
        lifecycle = "suspended"
    steps = Provisioning(steps_done=done, steps_total=2) if done is not None else None
    return TenantGraph.model_validate(
        {
            "tenant_id": name,
            "graph_iri": name,
            "commons": _text(listing.get("type")) == "Commons",
            "lifecycle": lifecycle,
            "provisioning": steps,
        }
    )


class EngineTenantGraphStore:
    """Reads the engine graph catalog as the verified caller; holds no state."""

    async def graphs(self, context: Any) -> list[TenantGraph]:
        answer = await engine_send(context, "ListGraphs", {})
        rows = answer.get("graphs") if isinstance(answer, Mapping) else answer
        if not isinstance(rows, list):
            raise unavailable("the engine graph catalog is missing")
        try:
            return sorted(
                (_graph(row) for row in rows if isinstance(row, Mapping)),
                key=lambda graph: graph.graph_iri,
            )
        except (KeyError, ValidationError):
            raise unavailable("the engine graph listing is malformed") from None


def _store(context: Any) -> TenantGraphStore:
    return bound_service(
        context, "tenant_graph_store", reason="tenant graph store is not composed"
    )


async def handle_tenants_graphs_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    graphs = await _store(context).graphs(context)
    cursor = params.get("cursor")
    rest = [g for g in graphs if cursor is None or g.graph_iri > cursor]
    limit = params.get("limit", 50)
    page = rest[:limit]
    more = len(rest) > limit
    return {
        "value": TenantGraphsPage(
            graphs=page, next_cursor=page[-1].graph_iri if more else None
        ).model_dump(mode="json")
    }


async def _owning_modules(context: Any, graph: str) -> dict[str, str]:
    """Class IRI to owning module, from the engine's own class terms of ``graph``."""
    owners: dict[str, str] = {}
    cursor: str | None = None
    while True:
        view = await engine_send_on(
            context,
            SCHEMA_METHOD,
            {"cursor": cursor, "kind": "class", "limit": _PAGE},
            graph,
        )
        if not isinstance(view, Mapping):
            raise unavailable("the engine class terms are missing")
        for term in view.get("terms") or ():
            owners[str(term["iri"])] = str(term["source_id"])
        cursor = view.get("next_cursor")
        if not cursor:
            return owners


async def handle_tenants_graphs_modules(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    graph = params["graph_iri"]
    if graph not in {g.graph_iri for g in await _store(context).graphs(context)}:
        raise OperationRefused("NOT_FOUND")
    counted = await engine_send_on(context, COUNT_METHOD, {}, graph)
    classes = counted.get("by_class") if isinstance(counted, Mapping) else None
    if not isinstance(classes, list) or not isinstance(counted.get("node_count"), int):
        raise unavailable("the engine class counts are missing")
    owners = await _owning_modules(context, graph)
    totals: dict[str, int] = {}
    for row in classes:
        module = owners.get(str(row["class"]), UNCLASSIFIED)
        totals[module] = totals.get(module, 0) + int(row["node_count"])
    ordered = sorted(totals.items(), key=lambda item: (-item[1], item[0]))
    return {
        "value": TenantGraphModules(
            graph_iri=graph,
            node_count=counted["node_count"],
            modules=[ModuleCount(module=m, node_count=n) for m, n in ordered],
        ).model_dump(mode="json")
    }


def operations() -> tuple[OpSpec, ...]:
    module = "arbora.api.ops.tenant_graphs"
    return (
        build_read_op(
            op_id="tenants.graphs.list",
            summary="List the graphs the caller may read with their lifecycle",
            examples=("list the tenant graphs",),
            params=TenantGraphsListParams,
            result=TenantGraphsResult,
            handler=f"{module}.handle_tenants_graphs_list",
            scope=SCOPE,
        ),
        build_read_op(
            op_id="tenants.graphs.modules",
            summary="Count one graph's nodes by the ontology module that owns their class",
            examples=("which modules own the nodes of this graph",),
            params=TenantGraphsModulesParams,
            result=TenantGraphModulesResult,
            handler=f"{module}.handle_tenants_graphs_modules",
            scope=SCOPE,
        ),
    )


specs = operations

__all__ = [
    "EngineTenantGraphStore",
    "TenantGraphStore",
    "handle_tenants_graphs_list",
    "handle_tenants_graphs_modules",
    "operations",
    "specs",
]
