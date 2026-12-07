"""The graph-backed world port behind the served world operations.

One port serves the six ``world.*`` reads from the tenant graph through the
engine's existing node reads, sent as the verified caller:
``GetNodesByLabel`` and ``GetNodePropertiesBatch`` — the city port's method
set, nothing new. The engine serves no spatial method, so the box, the
distance, the track order, the timeline order, the census and the identity
match are computed client-side by :mod:`arbora.world.queries` from plain
graph facts. Arbora keeps no registry and stores nothing: the layer registry
is the graph itself, and every read is bounded.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.engine_calls import engine_send, node_rows
from arbora.world import queries

#: Labels of the positioned facts the box and the nearby read serve (R002/R003).
POSITION_LABELS: tuple[str, ...] = (
    "Fix",
    "Place",
    "Airport",
    "Corridor",
    "Airspace",
    "Camera",
    "GroundStation",
    "Datacenter",
    "Dam",
    "SubmarineCable",
)

#: The four geospatial event labels the timeline reads, plus the fixes (R005).
EVENT_LABELS: tuple[str, ...] = (
    "EarthquakeEvent",
    "WildfireEvent",
    "SpaceLaunchEvent",
    "CycloneAdvisoryEvent",
)
TIMELINE_LABELS: tuple[str, ...] = (*EVENT_LABELS, "Fix")

#: The asset and place labels the entity resolve scans by mark (R007).
ASSET_LABELS: tuple[str, ...] = (
    "Aircraft",
    "Vessel",
    "SpaceObject",
    "GroundStation",
    "Camera",
    "Place",
    "Airport",
)

#: The twenty classes ``geospatial-v1`` declares — the rollup's census (R006).
GEOSPATIAL_CLASSES: tuple[str, ...] = (
    "Aircraft",
    "Vessel",
    "SpaceObject",
    "GroundStation",
    "Camera",
    "Datacenter",
    "Dam",
    "SubmarineCable",
    "Airport",
    "Corridor",
    "Airspace",
    "Fix",
    "Track",
    "Prediction",
    "ForecastCone",
    "CoverageVolume",
    "EarthquakeEvent",
    "WildfireEvent",
    "SpaceLaunchEvent",
    "CycloneAdvisoryEvent",
)

#: One label read is bounded; the rollup is a low-cadence census.
LABEL_LIMIT = 512

#: The service name the world handlers read from ``context.services``.
WORLD_SERVICES: tuple[str, ...] = ("world_queries",)

#: The one label the world model never reads: people are not a query type
#: of the world model (``MEDULLA-GEOSPATIAL-R001``), so a ``Person``-labeled
#: node is refused on every path, including the by-id batch read.
PERSON_LABEL = "Person"

#: The greatest radius the nearby read serves: two thirds of the great circle.
MAX_RADIUS_KM = 20000.0


def _pack_row(row: tuple[str, Mapping[str, Any]]) -> tuple[str, dict[str, Any]]:
    node_id, properties = row
    return node_id, dict(properties)


async def _by_label(context: Any, label: str) -> list[tuple[str, dict[str, Any]]]:
    request: dict[str, Any] = {"label": label, "limit": LABEL_LIMIT}
    return [
        _pack_row(row)
        for row in node_rows(await engine_send(context, "GetNodesByLabel", request))
    ]


async def _positioned(context: Any) -> dict[str, list[tuple[str, dict[str, Any]]]]:
    """One bounded read per positioned label; every read is as the caller."""
    return {label: await _by_label(context, label) for label in POSITION_LABELS}


def _check_box(west: float, south: float, east: float, north: float) -> None:
    """The closed-box guards; an antimeridian-crossing box is a named limitation."""
    if not -90.0 <= south <= 90.0 or not -90.0 <= north <= 90.0:
        raise OperationRefused(
            "INVALID_ARGUMENT", {"reason": "latitude outside -90..90"}
        )
    if not -180.0 <= west <= 180.0 or not -180.0 <= east <= 180.0:
        raise OperationRefused(
            "INVALID_ARGUMENT", {"reason": "longitude outside -180..180"}
        )
    if south > north:
        raise OperationRefused("INVALID_ARGUMENT", {"reason": "south exceeds north"})
    if west > east:
        raise OperationRefused(
            "INVALID_ARGUMENT",
            {
                "reason": "west exceeds east (antimeridian-crossing boxes are not served)"
            },
        )


def _check_radius(radius_km: float) -> None:
    if not 0.0 < radius_km <= MAX_RADIUS_KM:
        raise OperationRefused(
            "INVALID_ARGUMENT",
            {"reason": f"radius_km outside (0, {MAX_RADIUS_KM:g}]"},
        )


def _require_time(value: Any, which: str) -> datetime:
    parsed = queries.parse_time(value)
    if parsed is None:
        raise OperationRefused(
            "INVALID_ARGUMENT", {"reason": f"the {which} does not read as a time"}
        )
    return parsed


def _paged(
    matches: list[dict[str, Any]], limit: int, order: Any
) -> tuple[list[dict[str, Any]], int, bool]:
    """Dedupe by node id, order, page: the one envelope rule every read shares."""
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for item in sorted(matches, key=order):
        if item["id"] in seen:
            continue
        seen.add(item["id"])
        unique.append(item)
    return unique[:limit], len(unique), len(unique) > limit


def _node(
    tenant: str, node_id: str, label: str | None, properties: Mapping[str, Any]
) -> dict[str, Any]:
    """One resolved node with its provenance, as the city chunk serves it."""
    return {
        "id": node_id,
        "class": label,
        "properties": dict(properties),
        "provenance": {
            "tenant": str(tenant),
            "node": node_id,
            "source": "graph",
        },
    }


def _class_of(properties: Mapping[str, Any]) -> str | None:
    """The class a directly-read node names, from the labels its blob carries."""
    labels = properties.get("labels")
    if isinstance(labels, (list, tuple)) and labels:
        return str(labels[0])
    declared = properties.get("class")
    return str(declared) if isinstance(declared, str) else None


def _refuse_person(properties: Mapping[str, Any]) -> None:
    """The ethics boundary on the by-id path: a ``Person``-labeled node is unknown.

    Every label-scoped read is confined to the world model's own labels, but
    the batch read by node id can be pointed at any node in the tenant graph.
    The labels the returned blob carries are therefore inspected, and a
    ``Person``-labeled node is refused as an unknown entity — the port never
    reads a ``Person``-label node (``ARBORA-WORLD-R001``), and a refusal that
    named the label would leak the node's existence.
    """
    labels = properties.get("labels")
    named: set[str] = (
        {str(label) for label in labels} if isinstance(labels, (list, tuple)) else set()
    )
    declared = properties.get("class")
    if isinstance(declared, str):
        named.add(declared)
    if PERSON_LABEL in named:
        raise OperationRefused("NOT_FOUND", {"reason": "unknown entity"})


class GraphWorldPort:
    """Serve each world read from the tenant graph as the bound caller."""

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
    ) -> Any:
        _check_box(west, south, east, north)
        rows = await _positioned(context)
        matches: list[dict[str, Any]] = []
        for label, page in rows.items():
            for node_id, properties in page:
                point = queries.coordinate_of(properties)
                if point is not None and queries.in_bbox(
                    point, west, south, east, north
                ):
                    matches.append(queries.item_of(node_id, label, properties))
        items, total, truncated = _paged(matches, limit, lambda item: item["id"])
        return {
            "version": 1,
            "bbox": {
                "west": west,
                "south": south,
                "east": east,
                "north": north,
            },
            "labels": list(POSITION_LABELS),
            "items": items,
            "total": total,
            "truncated": truncated,
        }

    async def nearby(
        self,
        *,
        tenant: str,
        latitude: float,
        longitude: float,
        radius_km: float,
        limit: int,
        context: Any,
    ) -> Any:
        _check_radius(radius_km)
        rows = await _positioned(context)
        matches: list[dict[str, Any]] = []
        for label, page in rows.items():
            for node_id, properties in page:
                point = queries.coordinate_of(properties)
                if point is None:
                    continue
                distance = queries.haversine_km(latitude, longitude, point[0], point[1])
                if distance <= radius_km:
                    item = queries.item_of(node_id, label, properties)
                    item["distance_km"] = distance
                    matches.append(item)
        items, total, truncated = _paged(
            matches, limit, lambda item: (item["distance_km"], item["id"])
        )
        return {
            "version": 1,
            "center": {"latitude": latitude, "longitude": longitude},
            "radius_km": radius_km,
            "items": items,
            "total": total,
            "truncated": truncated,
        }

    async def track(self, *, tenant: str, asset: str, context: Any) -> Any:
        page = await _by_label(context, "Fix")
        fixes = [
            (node_id, properties)
            for node_id, properties in page
            if queries.names_asset(node_id, properties, asset)
        ]
        fixes.sort(key=queries.fix_order)
        items = [
            queries.item_of(node_id, "Fix", properties) for node_id, properties in fixes
        ]
        moments = [
            moment
            for moment in (queries.time_of(props) for _, props in fixes)
            if moment is not None
        ]
        return {
            "version": 1,
            "asset": asset,
            "fixes": items,
            "count": len(items),
            "first_seen": queries.iso_of(min(moments)) if moments else None,
            "last_seen": queries.iso_of(max(moments)) if moments else None,
        }

    async def timeline(
        self, *, tenant: str, start: Any, end: Any, limit: int, context: Any
    ) -> Any:
        start_at = _require_time(start, "start")
        end_at = _require_time(end, "end")
        if start_at > end_at:
            raise OperationRefused(
                "INVALID_ARGUMENT", {"reason": "the window starts after it ends"}
            )
        matches: list[tuple[datetime, str, dict[str, Any]]] = []
        for label in TIMELINE_LABELS:
            page = await _by_label(context, label)
            for node_id, properties in page:
                moment = queries.time_of(properties)
                # An untimeable fact is never served as timed.
                if moment is None or not queries.in_window(moment, start_at, end_at):
                    continue
                matches.append(
                    (moment, node_id, queries.item_of(node_id, label, properties))
                )
        matches.sort(key=lambda trip: (trip[0], trip[1]))
        seen: set[str] = set()
        items: list[dict[str, Any]] = []
        for _moment, node_id, item in matches:
            if node_id in seen:
                continue
            seen.add(node_id)
            items.append(item)
        return {
            "version": 1,
            "window": {
                "start": queries.iso_of(start_at),
                "end": queries.iso_of(end_at),
            },
            "items": items[:limit],
            "total": len(items),
            "truncated": len(items) > limit,
        }

    async def layers(self, *, tenant: str, context: Any) -> Any:
        rows: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        for label in GEOSPATIAL_CLASSES:
            rows[label] = await _by_label(context, label)
        return {
            "version": 1,
            "layers": queries.rollup_of(rows),
            "classes_total": len(GEOSPATIAL_CLASSES),
            "generated_at": queries.iso_of(datetime.now(UTC)),
        }

    async def resolve(self, *, tenant: str, entity: str, context: Any) -> Any:
        # Identity path one: the entity as a node id.
        rows = node_rows(
            await engine_send(context, "GetNodePropertiesBatch", {"node_ids": [entity]})
        )
        if rows:
            node_id, properties = _pack_row(rows[0])
            _refuse_person(properties)
            return {
                "version": 1,
                "entity": entity,
                "found": True,
                "node": _node(tenant, node_id, _class_of(properties), properties),
            }
        # Identity path two: the mark scan over the asset and place labels.
        for label in ASSET_LABELS:
            page = await _by_label(context, label)
            for node_id, properties in page:
                if queries.names_asset(node_id, properties, entity):
                    return {
                        "version": 1,
                        "entity": entity,
                        "found": True,
                        "node": _node(tenant, node_id, label, properties),
                    }
        raise OperationRefused("NOT_FOUND", {"reason": "unknown entity"})
