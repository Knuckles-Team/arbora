"""Served world queries over the geospatial world model (ARBORA-WORLD-R001).

The six ``world.*`` reads the fleet serves beside the city layout: a box, a
great-circle nearby, one asset's fix record, a time window, the native
ontology rollup and one entity resolution. Every operation reads through the
one graph-backed port (:mod:`arbora.world.world_ports`); arbora stores
nothing and holds no second registry. An uncomposed port fails closed with a
typed ``UNAVAILABLE``, a malformed query with ``INVALID_ARGUMENT`` and an
unknown entity with ``NOT_FOUND``. The envelopes are honest (every item
carries its estimate kind, source and time) and are the single source of
truth the Phase 5 renderers consume (locked D1).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Protocol, runtime_checkable

from pydantic import Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_read_op, read_op_models
from arbora.api.registry import OpSpec


@runtime_checkable
class WorldQueryPort(Protocol):
    """The one typed port Arbora calls the world reads through.

    The port is composed as ``world_queries`` by the served process. It
    serves each envelope computed from the tenant graph, or raises a closed
    arbora refusal (``INVALID_ARGUMENT`` for a malformed box, radius, window
    or entity bound, ``NOT_FOUND`` for an unknown entity).
    """

    async def bbox(
        self,
        *,
        tenant: str,
        west: float,
        south: float,
        east: float,
        north: float,
        limit: int,
        context: Any,
    ) -> Mapping[str, Any]: ...

    async def nearby(
        self,
        *,
        tenant: str,
        latitude: float,
        longitude: float,
        radius_km: float,
        limit: int,
        context: Any,
    ) -> Mapping[str, Any]: ...

    async def track(
        self, *, tenant: str, asset: str, context: Any
    ) -> Mapping[str, Any]: ...

    async def timeline(
        self, *, tenant: str, start: Any, end: Any, limit: int, context: Any
    ) -> Mapping[str, Any]: ...

    async def layers(self, *, tenant: str, context: Any) -> Mapping[str, Any]: ...

    async def resolve(
        self, *, tenant: str, entity: str, context: Any
    ) -> Mapping[str, Any]: ...


class WorldBboxParams(Params):
    """A closed WGS84 box; antimeridian-crossing boxes are a named limitation."""

    west: float = Field(ge=-180, le=180)
    south: float = Field(ge=-90, le=90)
    east: float = Field(ge=-180, le=180)
    north: float = Field(ge=-90, le=90)
    limit: int = Field(default=256, ge=1, le=1024)


class WorldNearbyParams(Params):
    """A centre point and a great-circle radius."""

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    radius_km: float = Field(gt=0, le=20000)
    limit: int = Field(default=64, ge=1, le=1024)


class WorldTrackParams(Params):
    """One asset's mark: a registration, an MMSI, a NORAD id, a callsign."""

    asset: str = Field(min_length=1, max_length=512)


class WorldTimelineParams(Params):
    """A closed time window; bounds read as epoch seconds or ISO-8601."""

    start: str | int
    end: str | int
    limit: int = Field(default=256, ge=1, le=1024)


class WorldEntityResolveParams(Params):
    """One entity: a node id or a mark."""

    entity: str = Field(min_length=1, max_length=2048)


WorldBboxResult = read_op_models("WorldBbox")[1]
WorldNearbyResult = read_op_models("WorldNearby")[1]
WorldTrackResult = read_op_models("WorldTrack")[1]
WorldTimelineResult = read_op_models("WorldTimeline")[1]
WorldLayersRollupParams, WorldLayersRollupResult = read_op_models("WorldLayersRollup")
WorldEntityResolveResult = read_op_models("WorldEntityResolve")[1]


def _port(context: Any) -> Any:
    port = context.services.get("world_queries")
    if port is None:
        raise OperationRefused("UNAVAILABLE", {"reason": "world query engine unbound"})
    return port


def _envelope(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise OperationRefused("UNAVAILABLE", {"reason": "world envelope malformed"})
    return {"value": dict(value)}


async def handle_world_bbox(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Serve the positioned facts inside the closed box."""
    model = WorldBboxParams.model_validate(dict(params))
    port = _port(context)
    return _envelope(
        await port.bbox(
            tenant=context.caller.tenant,
            west=model.west,
            south=model.south,
            east=model.east,
            north=model.north,
            limit=model.limit,
            context=context,
        )
    )


async def handle_world_nearby(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Serve the positioned facts within the great-circle radius."""
    model = WorldNearbyParams.model_validate(dict(params))
    port = _port(context)
    return _envelope(
        await port.nearby(
            tenant=context.caller.tenant,
            latitude=model.latitude,
            longitude=model.longitude,
            radius_km=model.radius_km,
            limit=model.limit,
            context=context,
        )
    )


async def handle_world_track(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Serve one asset's fix record; an asset with no fixes is the empty record."""
    model = WorldTrackParams.model_validate(dict(params))
    port = _port(context)
    return _envelope(
        await port.track(
            tenant=context.caller.tenant, asset=model.asset, context=context
        )
    )


async def handle_world_timeline(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Serve the timed facts inside the closed window."""
    model = WorldTimelineParams.model_validate(dict(params))
    port = _port(context)
    return _envelope(
        await port.timeline(
            tenant=context.caller.tenant,
            start=model.start,
            end=model.end,
            limit=model.limit,
            context=context,
        )
    )


async def handle_world_layers_rollup(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Serve the geospatial class census — the native ontology rollup."""
    WorldLayersRollupParams.model_validate(dict(params))
    port = _port(context)
    return _envelope(await port.layers(tenant=context.caller.tenant, context=context))


async def handle_world_entity_resolve(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Serve one entity by node id or mark; an unknown entity is refused."""
    model = WorldEntityResolveParams.model_validate(dict(params))
    port = _port(context)
    return _envelope(
        await port.resolve(
            tenant=context.caller.tenant, entity=model.entity, context=context
        )
    )


def operations() -> tuple[OpSpec, ...]:
    h = "arbora.api.ops.world.handle_"
    return (
        build_read_op(
            op_id="world.bbox",
            summary="Read the world facts inside a bounding box",
            examples=("what is inside this box", "show the world in this box"),
            params=WorldBboxParams,
            result=WorldBboxResult,
            handler=h + "world_bbox",
            scope="fleet:read",
        ),
        build_read_op(
            op_id="world.nearby",
            summary="Read the world facts near a point",
            examples=("what is near this point", "show what is around here"),
            params=WorldNearbyParams,
            result=WorldNearbyResult,
            handler=h + "world_nearby",
            scope="fleet:read",
        ),
        build_read_op(
            op_id="world.track",
            summary="Read one asset's fix record from the world model",
            examples=("track this aircraft", "show the trail of this vessel"),
            params=WorldTrackParams,
            result=WorldTrackResult,
            handler=h + "world_track",
            scope="fleet:read",
        ),
        build_read_op(
            op_id="world.timeline",
            summary="Read the world events inside a time window",
            examples=("what happened in this window", "show the timeline"),
            params=WorldTimelineParams,
            result=WorldTimelineResult,
            handler=h + "world_timeline",
            scope="fleet:read",
        ),
        build_read_op(
            op_id="world.layers.rollup",
            summary="Read the geospatial layer census across the world model",
            examples=("show the world layers", "what does the world model hold"),
            params=WorldLayersRollupParams,
            result=WorldLayersRollupResult,
            handler=h + "world_layers_rollup",
            scope="fleet:read",
        ),
        build_read_op(
            op_id="world.entity.resolve",
            summary="Resolve one world entity by node id or registered mark",
            examples=("resolve this entity", "look up this registration"),
            params=WorldEntityResolveParams,
            result=WorldEntityResolveResult,
            handler=h + "world_entity_resolve",
            scope="fleet:read",
        ),
    )
