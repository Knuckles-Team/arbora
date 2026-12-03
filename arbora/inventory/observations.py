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


def _measures(
    system: Mapping[str, Any], management: Mapping[str, Any]
) -> dict[str, Any]:
    out: dict[str, Any] = {}
    devices = system.get("storage_devices") or ()
    size = sum(int(d.get("size_bytes") or 0) for d in devices)
    used = sum(int(d.get("used_bytes") or 0) for d in devices)
    if size > 0 and any("used_bytes" in d for d in devices):
        out["diskUsedFraction"] = _fraction(used, size)
    load = system.get("load1m", system.get("load_1m"))
    if load is not None:
        out["load1m"] = load
    sensors = management.get("sensors") or {}
    fans = [f.get("rpm") for f in sensors.get("fans", ()) if f.get("rpm") is not None]
    if fans:
        out["fanRpm"] = [int(rpm) for rpm in fans]
    temps = [
        t.get("celsius")
        for t in sensors.get("temperatures", ())
        if t.get("celsius") is not None
    ]
    if temps:
        out["temperatureC"] = max(temps)
    return out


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
        system = next(
            (p.payload for p in bundle.probes if p.kind == "system" and p.host == name),
            {},
        )
        management = next(
            (
                p.payload
                for p in bundle.probes
                if p.kind == "management" and p.host == name
            ),
            {},
        )
        measures = _measures(system, management)
        if not measures:
            continue
        for metric, value in sorted(measures.items()):
            entity = RecordEntity(
                f"{name}:{metric}:{at_ms}",
                "MachineObservation",
                {metric: value, "observedAt": bundle.collected_at},
            )
            entities.append(entity)
            relationships.append(RecordRelationship(entity.id, "observesMachine", iri))
    return RecordSet(tuple(entities), tuple(relationships))
