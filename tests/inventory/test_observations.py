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
    at_ms = 1_796_292_000_000
    ids = {e.id: e for e in records.entities}
    assert set(ids) == {
        f"alpha:diskUsedFraction:{at_ms}",
        f"alpha:load1m:{at_ms}",
        f"beta:diskUsedFraction:{at_ms}",
        f"beta:load1m:{at_ms}",
        f"beta:fanRpm:{at_ms}",
        f"beta:temperatureC:{at_ms}",
    }
    assert ids[f"alpha:diskUsedFraction:{at_ms}"].properties == {
        "diskUsedFraction": 0.25,
        "observedAt": COLLECTED_AT,
    }
    assert ids[f"alpha:load1m:{at_ms}"].properties["load1m"] == 0.5
    # beta adds the management probe: fans in sensor order and the highest temperature.
    assert ids[f"beta:fanRpm:{at_ms}"].properties["fanRpm"] == [4200, 4300]
    assert ids[f"beta:temperatureC:{at_ms}"].properties["temperatureC"] == 55
    assert not any("alpha:fanRpm" in i or "alpha:temperatureC" in i for i in ids)
    assert {r.relationship for r in records.relationships} == {"observesMachine"}
    assert {r.target for r in records.relationships} == {ALPHA, BETA}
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


@pytest.mark.spec("ARBORA-OPS-R959.13")
def test_two_observations_at_different_times_both_persist() -> None:
    first = bundle("sha256:" + "0" * 64)
    later = first.model_copy(update={"collected_at": "2026-12-03T10:05:00.000Z"})
    one = build_observations([("alpha", ALPHA)], first)
    two = build_observations([("alpha", ALPHA)], later)
    assert {e.id for e in one.entities}.isdisjoint({e.id for e in two.entities})
    assert {e.id.split(":")[1] for e in one.entities} == {
        e.id.split(":")[1] for e in two.entities
    }
