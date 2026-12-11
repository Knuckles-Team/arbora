"""Machine pressure observations from the probe bundle (ARBORA-OPS-R959.13).

Pure: one ``MachineObservation`` per machine that has a probe payload.
Only ``observedAt`` carries a time, and it is the bundle's ``collected_at``.
"""

from __future__ import annotations

import datetime as _dt
from collections.abc import Mapping, Sequence
from typing import Any

from arbora.inventory.records import RecordEntity, RecordRelationship, RecordSet
from arbora.inventory.snapshot import InventoryBundle

__all__ = ["build_observations"]

_DIGITS = 6


def _epoch_ms(at: str) -> int:
    """Milliseconds since the epoch of an RFC 3339 UTC time with milliseconds."""
    moment = _dt.datetime.strptime(at, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=_dt.UTC)
    return int(moment.timestamp()) * 1000 + moment.microsecond // 1000


def _fraction(used: int, size: int) -> float:
    """``used / size`` rounded to six places, from integers only."""
    scaled = (used * 10**_DIGITS * 2 + size) // (size * 2)
    return scaled / 10**_DIGITS


def _disk_fraction(system: Mapping[str, Any]) -> float | None:
    """``used / size`` over every storage device, when sizes and usage are known."""
    devices = system.get("storage_devices") or ()
    size = sum(int(d.get("size_bytes") or 0) for d in devices)
    if size <= 0 or not any("used_bytes" in d for d in devices):
        return None
    used = sum(int(d.get("used_bytes") or 0) for d in devices)
    return _fraction(used, size)


def _fan_rpms(management: Mapping[str, Any]) -> list[int]:
    fans = (management.get("sensors") or {}).get("fans", ())
    return [int(f["rpm"]) for f in fans if f.get("rpm") is not None]


def _temperature(management: Mapping[str, Any]) -> float | None:
    temps = (management.get("sensors") or {}).get("temperatures", ())
    readings = [t.get("celsius") for t in temps if t.get("celsius") is not None]
    return max(readings) if readings else None


def _measures(
    system: Mapping[str, Any], management: Mapping[str, Any]
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    fraction = _disk_fraction(system)
    if fraction is not None:
        out["diskUsedFraction"] = fraction
    load = system.get("load1m", system.get("load_1m"))
    if load is not None:
        out["load1m"] = load
    fans = _fan_rpms(management)
    if fans:
        out["fanRpm"] = fans
    temperature = _temperature(management)
    if temperature is not None:
        out["temperatureC"] = temperature
    return out


def _observation_inputs(
    bundle: InventoryBundle, name: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The system and management probe payloads of one host."""
    system = next(
        (p.payload for p in bundle.probes if p.kind == "system" and p.host == name),
        {},
    )
    management = next(
        (p.payload for p in bundle.probes if p.kind == "management" and p.host == name),
        {},
    )
    return system, management


def _observation_records(
    name: str, bundle: InventoryBundle, at_ms: int
) -> list[RecordEntity]:
    """One record per measure of one machine at the bundle's collected time."""
    system, management = _observation_inputs(bundle, name)
    measures = _measures(system, management)
    return [
        RecordEntity(
            f"{name}:{metric}:{at_ms}",
            "MachineObservation",
            {metric: value, "observedAt": bundle.collected_at},
        )
        for metric, value in sorted(measures.items())
    ]


def build_observations(
    machines: Sequence[tuple[str, str]], bundle: InventoryBundle
) -> RecordSet:
    """``machines`` are ``(host name, machine IRI)``.

    One record per host, metric and time, keyed ``<host>:<metric>:<observed_at_ms>``,
    so a delta write never overwrites an earlier observation.
    """
    entities: list[RecordEntity] = []
    relationships: list[RecordRelationship] = []
    at_ms = _epoch_ms(bundle.collected_at)
    for name, iri in machines:
        for entity in _observation_records(name, bundle, at_ms):
            entities.append(entity)
            relationships.append(RecordRelationship(entity.id, "observesMachine", iri))
    return RecordSet(tuple(entities), tuple(relationships))
