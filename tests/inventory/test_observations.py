"""Machine pressure observations (ARBORA-OPS-R959.13)."""

from __future__ import annotations

import pytest

from arbora.inventory.observations import build_observations
from tests.inventory._world import COLLECTED_AT, bundle, probe, system_payload

ALPHA, BETA = "urn:machine:uuid:" + "a" * 32, "urn:machine:uuid:" + "b" * 32


@pytest.mark.spec("ARBORA-OPS-R959.13")
def test_bundle_maps_disk_load_fans_and_temperature_and_omits_missing_fields() -> None:
    snapshot = bundle("sha256:" + "0" * 64)
    records = build_observations([("alpha", ALPHA), ("beta", BETA)], snapshot)
    by_machine = {
        r.target: next(e for e in records.entities if e.id == r.source)
        for r in records.relationships
    }
    alpha, beta = by_machine[ALPHA], by_machine[BETA]
    assert alpha.node_type == "MachineObservation"
    # alpha has a system probe only: disk and load, no fans or temperature.
    assert alpha.properties == {
        "diskUsedFraction": 0.25,
        "load1m": 0.5,
        "observedAt": COLLECTED_AT,
    }
    # beta adds the management probe: fans in sensor order and the highest temperature.
    assert beta.properties["fanRpm"] == [4200, 4300]
    assert beta.properties["temperatureC"] == 55
    assert {r.relationship for r in records.relationships} == {"observesMachine"}
    # A machine with no measurable payload gets no observation.
    bare = bundle("sha256:" + "0" * 64).model_copy(
        update={
            "probes": (
                probe(
                    "system",
                    "alpha",
                    "tunnel-manager-mcp",
                    "tm_system_get_hardware",
                    system_payload(None, reachable=False),
                ),
            )
        }
    )
    assert build_observations([("alpha", ALPHA)], bare).entities == ()
