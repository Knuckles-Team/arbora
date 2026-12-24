"""Fleet city layout: the engine world view's one spatial query (ARBORA-FLEET-R084).

Arbora serves the layout of the fleet tenant: districts and buildings derived
from the fleet catalog, with the stored manual overrides applied. The engine has
no spatial method (``MEDULLA-WORLD-VIEW-R003``): the port computes the layout
client-side from plain graph reads and serves its envelope unchanged. An
uncomposed port fails closed with a typed ``UNAVAILABLE``.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Protocol, runtime_checkable

from pydantic import Field

from arbora.api.invoke.executor import ExecutionContext
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import (
    Params,
    build_read_op,
    build_write_op,
    read_op_models,
)
from arbora.api.ops.engine_calls import decode, engine_send
from arbora.api.registry import Confirm, OpSpec, Verb
from arbora.core.sparql_terms import solutions

#: The edit-layer write replays under the engine's world-view edit-layer version
#: write (ARBORA-FLEET-R087); arbora keeps no store of its own.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "fleet.city.edit_layer.put": "medulla:CreateNodeIfAbsent/CompareAndSetNodeFields",
    }
)

#: Edit refusals the port reports, carried as the reason of the one closed code
#: ``REVISION_CONFLICT``.
_EDIT_REFUSALS = frozenset({"PIN_COLLISION", "STALE_EDIT"})

CityLayoutParams, CityLayoutResult = read_op_models("CityLayout")


@runtime_checkable
class CityLayoutPort(Protocol):
    """The one typed port Arbora calls the engine spatial query through.

    The port is composed as ``city_layout`` by the served process. It
    returns the engine's stable layout envelope, or raises a closed arbora
    refusal (``SUBJECT_ACCESS_DENIED`` for an unknown tenant, ``NOT_FOUND``
    for an unknown layout), both preserved from the engine.
    """

    async def layout(
        self, *, tenant: str, context: ExecutionContext
    ) -> Mapping[str, Any]: ...


async def handle_city_layout(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Serve the tenant's engine world-view layout envelope unchanged."""
    CityLayoutParams.model_validate(dict(params))
    port = context.services.get("city_layout")
    if port is None:
        raise OperationRefused("UNAVAILABLE", {"reason": "world view engine unbound"})
    envelope = await port.layout(tenant=context.caller.tenant, context=context)
    if not isinstance(envelope, Mapping):
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "world view envelope malformed"}
        )
    return {"value": dict(envelope)}


class CityChunkParams(Params):
    """A cell range or an anchor node, plus the engine's opaque cursor."""

    cell_range: str | None = Field(default=None, min_length=1, max_length=256)
    anchor: str | None = Field(default=None, min_length=1, max_length=2048)
    cursor: str | None = Field(default=None, min_length=1, max_length=4096)


CityChunkResult = read_op_models("CityChunk")[1]
CityRulesParams, CityRulesResult = read_op_models("CityRules")
EditLayerGetParams, EditLayerGetResult = read_op_models("CityEditLayerGet")


class EditLayerPutParams(Params):
    edits: list[dict[str, Any]] = Field(min_length=1, max_length=1024)
    base_version: int = Field(ge=0)


EditLayerPutResult = read_op_models("CityEditLayerPut")[1]


def _port(context: Any, name: str, reason: str) -> Any:
    port = context.services.get(name)
    if port is None:
        raise OperationRefused("UNAVAILABLE", {"reason": reason})
    return port


def _envelope(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "world view envelope malformed"}
        )
    return {"value": dict(value)}


async def handle_city_chunk(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Forward tenant, range or anchor, and cursor; serve the chunk unchanged."""
    model = CityChunkParams.model_validate(dict(params))
    if (model.cell_range is None) == (model.anchor is None):
        raise OperationRefused(
            "INVALID_ARGUMENT", {"reason": "give exactly one of cell_range or anchor"}
        )
    port = _port(context, "city_chunk", "world view engine unbound")
    return _envelope(
        await port.chunk(
            tenant=context.caller.tenant,
            cell_range=model.cell_range,
            anchor=model.anchor,
            cursor=model.cursor,
            context=context,
        )
    )


async def handle_edit_layer_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Serve the edit layer with its version; arbora stores nothing."""
    EditLayerGetParams.model_validate(dict(params))
    port = _port(context, "city_edit_layer", "world view engine unbound")
    return _envelope(await port.get(tenant=context.caller.tenant, context=context))


async def handle_edit_layer_put(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Write one edit-layer version; the engine validates and records the actor."""
    model = EditLayerPutParams.model_validate(dict(params))
    port = _port(context, "city_edit_layer", "world view engine unbound")
    try:
        answer = await port.put(
            tenant=context.caller.tenant,
            edits=model.edits,
            base_version=model.base_version,
            context=context,
        )
    except OperationRefused as refused:
        reason = refused.details.get("reason") if refused.details else None
        if reason in _EDIT_REFUSALS:
            raise OperationRefused("REVISION_CONFLICT", {"reason": reason}) from refused
        raise
    return _envelope(answer)


async def handle_city_rules(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Serve the registry, growth rules and seed read from the engine."""
    CityRulesParams.model_validate(dict(params))
    port = _port(context, "city_rules", "world view engine unbound")
    return _envelope(await port.rules(tenant=context.caller.tenant, context=context))


CityClassesParams = read_op_models("CityClasses")[0]


class CityClassesResult(Params):
    connectors: list[dict[str, Any]]


_CORE = "https://knuckles-team.github.io/ontology/core#"
_INFRA = "https://knuckles-team.github.io/ontology/infrastructure#"
_PACK = "https://knuckles-team.github.io/ontology/connector-pack#"
_RDFS = "http://www.w3.org/2000/01/rdf-schema#"

#: The one fixed request that reads every imported pack's classes, the ancestors of
#: those classes in the core and infrastructure namespaces, and the capabilities
#: the pack provides. Arbora holds no class list and no connector name list.
CLASSES_QUERY = (
    "SELECT ?server ?kind ?iri WHERE { "
    f"?pack a <{_PACK}Connector> ; <{_RDFS}label> ?server . "
    f"{{ ?pack <{_PACK}declaresClass> ?iri . BIND('class' AS ?kind) }} UNION "
    f"{{ ?pack <{_PACK}declaresClass> ?own . "
    f"?own <{_RDFS}subClassOf>+ ?iri . "
    f"FILTER(STRSTARTS(STR(?iri), '{_CORE}') || STRSTARTS(STR(?iri), '{_INFRA}')) "
    "BIND('closure' AS ?kind) } UNION "
    f"{{ ?pack <{_CORE}providesCapability> ?iri . BIND('capability' AS ?kind) }} "
    "} ORDER BY ?server ?kind ?iri"
)
_KINDS = MappingProxyType(
    {"class": "classes", "closure": "closure", "capability": "capabilities"}
)
_PAGE = 100


async def _tool_counts(gateway: Any, context: Any) -> dict[str, int]:
    """Every connector's tool count, read through the bound fleet gateway."""
    counts: dict[str, int] = {}
    cursor: str | None = None
    while True:
        page = await gateway.servers(context.caller, cursor=cursor, limit=_PAGE)
        for row in page.get("servers", ()):
            counts[str(row["name"])] = int(row.get("tool_count", 0))
        cursor = page.get("next_cursor")
        if cursor is None:
            return counts


async def handle_city_classes(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Serve each connector's classes, their closure and capabilities, and tool count."""
    CityClassesParams.model_validate(dict(params))
    gateway = context.services.get("fleet_gateway")
    if gateway is None:
        raise OperationRefused("UNAVAILABLE", {"reason": "fleet catalog unbound"})
    answer = decode(await engine_send(context, "Sparql", {"query": CLASSES_QUERY}))
    rows = solutions(answer) if isinstance(answer, Mapping) else ()
    counts = await _tool_counts(gateway, context)
    found: dict[str, dict[str, set[str]]] = {}
    for row in rows:
        server, kind = str(row["server"]), _KINDS.get(str(row["kind"]))
        if kind is not None:
            entry = found.setdefault(server, {k: set() for k in _KINDS.values()})
            entry[kind].add(str(row["iri"]))
    return {
        "connectors": [
            {
                "server": server,
                **{kind: sorted(found[server][kind]) for kind in _KINDS.values()},
                "tool_count": counts.get(server, 0),
            }
            for server in sorted(found)
        ]
    }


def operations() -> tuple[OpSpec, ...]:
    h = "arbora.api.ops.fleet_city.handle_"
    return (
        build_read_op(
            op_id="fleet.city.chunk",
            summary="Read one bounded city chunk from the engine world view",
            examples=("show a city chunk",),
            params=CityChunkParams,
            result=CityChunkResult,
            handler=h + "city_chunk",
            scope="fleet:read",
        ),
        build_read_op(
            op_id="fleet.city.edit_layer.get",
            summary="Read the city edit layer and its version",
            examples=("show the city edit layer",),
            params=EditLayerGetParams,
            result=EditLayerGetResult,
            handler=h + "edit_layer_get",
            scope="fleet:read",
        ),
        build_write_op(
            verb=Verb.WRITE,
            op_id="fleet.city.edit_layer.put",
            summary="Write one city edit-layer version",
            examples=("save my city edits",),
            params=EditLayerPutParams,
            result=EditLayerPutResult,
            handler=h + "edit_layer_put",
            scope="fleet:control",
            confirm=Confirm.PLAN,
        ),
        build_read_op(
            op_id="fleet.city.rules",
            summary="Read the city mapping registry, growth rules and seed",
            examples=("show the city growth rules",),
            params=CityRulesParams,
            result=CityRulesResult,
            handler=h + "city_rules",
            scope="fleet:read",
        ),
        build_read_op(
            op_id="fleet.city.classes",
            summary="Read each connector's classes, class closure and capabilities",
            examples=("which classes does each connector declare",),
            params=CityClassesParams,
            result=CityClassesResult,
            handler=h + "city_classes",
            scope="fleet:read",
        ),
        build_read_op(
            op_id="fleet.city.layout",
            summary="Read the fleet tenant's city layout from the engine world view",
            examples=("show me the city layout",),
            params=CityLayoutParams,
            result=CityLayoutResult,
            handler="arbora.api.ops.fleet_city.handle_city_layout",
            scope="fleet:read",
        ),
    )
