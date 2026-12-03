"""Machine pressure observations from the probe bundle (ARBORA-OPS-R959.13).

Pure: one ``MachineObservation`` per machine that has a probe payload.
Only ``observedAt`` carries a time, and it is the bundle's ``collected_at``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

import medulla.engine as machine

from arbora.inventory.records import RecordEntity, RecordRelationship, RecordSet
from arbora.inventory.snapshot import InventoryBundle

__all__ = ["build_observations"]

_DIGITS = 6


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
    """``machines`` are ``(host name, machine IRI)``; a machine with no measure gets none."""
    entities: list[RecordEntity] = []
    relationships: list[RecordRelationship] = []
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
        observation = machine.machine_probe_id(iri, "observation", bundle.collected_at)
        entities.append(
            RecordEntity(
                observation.replace("urn:machine-probe:", "urn:machine-observation:"),
                "MachineObservation",
                {**measures, "observedAt": bundle.collected_at},
            )
        )
        relationships.append(
            RecordRelationship(entities[-1].id, "observesMachine", iri)
        )
    return RecordSet(tuple(entities), tuple(relationships))
