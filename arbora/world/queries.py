"""The pure world-query functions behind the served ``world.*`` operations.

Every function here is closed maths or shaping over plain graph facts: the
engine serves no spatial method (the ``ARBORA-FLEET-R084`` precedent), so the
box, the great-circle distance, the track order, the timeline order, the rollup
count and the identity match are computed here, client-side, from what the
graph holds. Nothing in this module refuses: a malformed query is the port's
typed refusal, and a fact that does not read is served as what it is — never
as more than the graph holds (ARBORA-WORLD-R008).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

#: Mean Earth radius in km (IUGG) — the haversine sphere.
EARTH_RADIUS_KM = 6371.0088

#: The estimate kinds a served fact can name; anything else reads unreported.
ESTIMATE_KINDS: tuple[str, ...] = ("observed", "estimated", "derived")
UNREPORTED = "unreported"

#: Property names a positioned fact's coordinates read, canonical first.
_LATITUDE_KEYS = ("geoLatitude", "latitude")
_LONGITUDE_KEYS = ("geoLongitude", "longitude")

#: Property names a fact's time reads, in precedence order. ``occurredAt``
#: is not one of them: the geospatial mapping contract links an event to the
#: place where it happened through ``occurredAt`` (its range is a ``Place``),
#: so a place IRI under that name never reads as a time.
_TIME_KEYS = ("observedAt", "eventTime", "validFrom")

#: Property names an asset's mark reads — the deterministic fix identity of
#: ``SCION-SOURCE-INGEST-R018`` is ``registration:reported-time``, so the mark
#: is the join ``world.track`` and ``world.entity.resolve`` read.
_MARK_KEYS = ("registeredMark", "registration", "callsign")

#: Property names an item's display name reads.
_NAME_KEYS = ("name", "callsign", "title", "place")


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """The great-circle distance between two WGS84 points, in km."""
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = (
        math.sin(dphi / 2) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2) ** 2
    )
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def _first_float(properties: Mapping[str, Any], keys: tuple[str, ...]) -> float | None:
    """The first readable finite number under ``keys``; ``None`` when none reads."""
    for key in keys:
        value = properties.get(key)
        if isinstance(value, bool) or value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            return number
    return None


def coordinate_of(properties: Mapping[str, Any]) -> tuple[float, float] | None:
    """One fact's WGS84 point, canonical first; ``None`` when it does not read.

    A geocoding stream lands its coordinates on a ``Place`` as ``latitude`` and
    ``longitude``; a fix carries them as ``geoLatitude`` and ``geoLongitude``.
    Both read to the one canonical point the envelopes serve.
    """
    lat = _first_float(properties, _LATITUDE_KEYS)
    lon = _first_float(properties, _LONGITUDE_KEYS)
    if lat is None or lon is None:
        return None
    if not (-90.0 <= lat <= 90.0) or not (-180.0 <= lon <= 180.0):
        return None
    return (lat, lon)


def in_bbox(
    point: tuple[float, float], west: float, south: float, east: float, north: float
) -> bool:
    """Closed-box membership of one ``(lat, lon)`` point; the edges are in."""
    lat, lon = point
    return west <= lon <= east and south <= lat <= north


def parse_time(value: Any) -> datetime | None:
    """One source time as an aware UTC datetime: epoch seconds or ISO-8601.

    An OpenSky epoch integer, an ISO string with a ``Z`` or an offset, and a
    numeric string all read; anything else reads as ``None`` — an unreadable
    time is never guessed.
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=UTC)
        except (OverflowError, OSError, ValueError):
            return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return datetime.fromtimestamp(float(text), tz=UTC)
        except ValueError:
            pass
        except (OverflowError, OSError):
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


def time_of(properties: Mapping[str, Any]) -> datetime | None:
    """One fact's time from its properties, in precedence order; ``None`` when untimed."""
    for key in _TIME_KEYS:
        parsed = parse_time(properties.get(key))
        if parsed is not None:
            return parsed
    return None


def in_window(moment: datetime, start: datetime, end: datetime) -> bool:
    """Closed-window membership ``[start, end]`` of one aware datetime."""
    return start <= moment <= end


def iso_of(moment: datetime | None) -> str | None:
    """One moment as the envelopes' ISO-8601 string; ``None`` stays ``None``."""
    return moment.isoformat() if moment is not None else None


def estimate_kind_of(properties: Mapping[str, Any]) -> str:
    """The honesty flag a fact serves: the graph's value, else ``unreported``.

    Observed facts are never relabelled and unreported facts never claim
    observed (``MEDULLA-GEOSPATIAL-R002``); an unrecognised value reads
    unreported, never a new kind.
    """
    kind = properties.get("estimateKind")
    if isinstance(kind, str):
        cleaned = kind.strip().lower()
        if cleaned in ESTIMATE_KINDS:
            return cleaned
    return UNREPORTED


def name_of(properties: Mapping[str, Any]) -> str | None:
    """One fact's display name from the properties it names; ``None`` when none does."""
    for key in _NAME_KEYS:
        value = properties.get(key)
        if isinstance(value, str) and value.strip():
            return value
    return None


def sequence_of(properties: Mapping[str, Any]) -> int:
    """One fix's track sequence; an unreadable sequence reads ``0``."""
    value = properties.get("fixSequence")
    if isinstance(value, bool) or value is None:
        return 0
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


_EPOCH_MIN = datetime.min.replace(tzinfo=UTC)


def fix_order(pair: tuple[str, Mapping[str, Any]]) -> tuple[Any, ...]:
    """The track order of one fix row: observed time, then sequence, then id.

    The sequence order is the track's own (``fixSequence``), never ingestion
    arrival order; an untimed fix sorts last, by id, and is served as what it
    is.
    """
    node_id, properties = pair
    moment = time_of(properties)
    return (moment is None, moment or _EPOCH_MIN, sequence_of(properties), node_id)


def names_asset(node_id: str, properties: Mapping[str, Any], asset: str) -> bool:
    """One node belongs to an asset when its id carries the mark or a mark names it.

    The deterministic fix identity (``registration:reported-time``) puts the
    mark in the node id; ``registeredMark``, ``registration`` and ``callsign``
    are the property paths the same identity reads.
    """
    if node_id == asset or node_id.startswith(f"{asset}:"):
        return True
    return any(
        isinstance(properties.get(key), str) and properties[key] == asset
        for key in _MARK_KEYS
    )


def item_of(node_id: str, label: str, properties: Mapping[str, Any]) -> dict[str, Any]:
    """One graph fact as one served item: honest, canonical, never over-claiming."""
    point = coordinate_of(properties)
    source = properties.get("source")
    return {
        "id": node_id,
        "class": label,
        "name": name_of(properties),
        "geoLatitude": point[0] if point else None,
        "geoLongitude": point[1] if point else None,
        "observedAt": iso_of(time_of(properties)),
        "estimateKind": estimate_kind_of(properties),
        "source": source if isinstance(source, str) else None,
    }


def rollup_of(
    rows_by_class: Mapping[str, Sequence[tuple[str, Mapping[str, Any]]]],
) -> list[dict[str, Any]]:
    """The census: one layer per geospatial class, counted honestly.

    Every class the port read appears, even at zero; ``latest_observed_at`` is
    the newest time the class's facts name; ``estimate_kinds`` counts the
    honesty flag across the class, ``unreported`` included — the rollup never
    rounds an unreported fact up to observed.
    """
    layers: list[dict[str, Any]] = []
    for label in sorted(rows_by_class):
        rows = rows_by_class[label]
        kinds: dict[str, int] = {kind: 0 for kind in (*ESTIMATE_KINDS, UNREPORTED)}
        latest: datetime | None = None
        for _node_id, properties in rows:
            kinds[estimate_kind_of(properties)] += 1
            moment = time_of(properties)
            if moment is not None and (latest is None or moment > latest):
                latest = moment
        layers.append(
            {
                "class": label,
                "count": len(rows),
                "latest_observed_at": iso_of(latest),
                "estimate_kinds": kinds,
            }
        )
    return layers
