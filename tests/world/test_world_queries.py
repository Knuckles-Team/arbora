"""The pure world-query functions: closed maths and honest shaping (L1)."""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import pytest

from arbora.world import queries


@pytest.mark.spec("ARBORA-WORLD-R002")
def test_bbox_keeps_only_points_in_the_box() -> None:
    box = (13.0, 52.0, 14.0, 53.0)  # west, south, east, north
    assert queries.in_bbox((52.52, 13.405), *box)
    # The closed box keeps its edges.
    assert queries.in_bbox((52.0, 13.0), *box)
    assert queries.in_bbox((53.0, 14.0), *box)
    assert not queries.in_bbox((52.52, 15.0), *box)
    assert not queries.in_bbox((51.0, 13.405), *box)


@pytest.mark.spec("ARBORA-WORLD-R003")
def test_haversine_distance_matches_the_great_circle() -> None:
    # One degree of latitude on the mean-Earth sphere: R * pi/180.
    expected = queries.EARTH_RADIUS_KM * math.pi / 180
    assert queries.haversine_km(0.0, 0.0, 1.0, 0.0) == pytest.approx(
        expected, abs=0.001
    )
    # The same degree is longer at the equator than at 60 degrees north.
    assert queries.haversine_km(0.0, 0.0, 0.0, 1.0) > queries.haversine_km(
        60.0, 0.0, 60.0, 1.0
    )
    # Symmetry and identity.
    assert queries.haversine_km(52.52, 13.405, 48.856, 2.352) == pytest.approx(
        queries.haversine_km(48.856, 2.352, 52.52, 13.405)
    )
    assert queries.haversine_km(52.52, 13.405, 52.52, 13.405) == 0.0


@pytest.mark.spec("ARBORA-WORLD-R004")
def test_track_orders_fixes_by_observed_time() -> None:
    early = ("fix:b:1", {"observedAt": 1733443200, "fixSequence": 2})
    late = ("fix:a:1", {"observedAt": 1733443260, "fixSequence": 1})
    untimed: tuple[str, dict[str, int]] = ("fix:c:1", {})
    ordered = sorted([late, untimed, early], key=queries.fix_order)
    # The observed time is primary; an untimed fix sorts last, by id.
    assert [node_id for node_id, _ in ordered] == ["fix:b:1", "fix:a:1", "fix:c:1"]
    # The sequence breaks ties inside one reported time, never reorders times.
    tie_a = ("fix:1", {"observedAt": 100, "fixSequence": 2})
    tie_b = ("fix:2", {"observedAt": 100, "fixSequence": 1})
    assert sorted([tie_a, tie_b], key=queries.fix_order)[0][0] == "fix:2"


@pytest.mark.spec("ARBORA-WORLD-R005")
def test_time_of_reads_epoch_and_iso() -> None:
    epoch = datetime.fromtimestamp(1733443200, tz=UTC)
    assert queries.time_of({"observedAt": 1733443200}) == epoch
    assert queries.time_of({"observedAt": "1733443200"}) == epoch
    assert queries.time_of({"observedAt": "2024-12-06T00:00:00Z"}) == epoch
    assert queries.time_of({"observedAt": "2024-12-06T00:00:00+00:00"}) == epoch
    # Precedence: observedAt reads first; occurredAt is the place link of
    # the mapping contract, never a time key.
    assert (
        queries.time_of(
            {
                "observedAt": 1733443200,
                "occurredAt": "https://knuckles-team.github.io/ontology/core#Place",
            }
        )
        == epoch
    )
    # An occurredAt that looks like a time still never reads as one.
    assert queries.time_of({"occurredAt": "2024-12-06T00:00:00Z"}) is None
    # An unreadable time reads as none, never a guess.
    assert queries.time_of({"observedAt": "yesterday"}) is None
    assert queries.time_of({}) is None
    assert queries.time_of({"observedAt": True}) is None


@pytest.mark.spec("ARBORA-WORLD-R005")
def test_timeline_sorts_and_windows() -> None:
    start = datetime(2024, 12, 6, 0, 0, tzinfo=UTC)
    end = datetime(2024, 12, 6, 1, 0, tzinfo=UTC)
    rows = [
        ("e:later", datetime(2024, 12, 6, 0, 50, tzinfo=UTC)),
        ("e:earlier", datetime(2024, 12, 6, 0, 10, tzinfo=UTC)),
        ("e:edge", end),
        ("e:outside", datetime(2024, 12, 6, 2, 0, tzinfo=UTC)),
    ]
    kept = [pair for pair in rows if queries.in_window(pair[1], start, end)]
    ordered = sorted(kept, key=lambda pair: (pair[1], pair[0]))
    # The closed window keeps its end edge; the order is time then id.
    assert [node_id for node_id, _ in ordered] == ["e:earlier", "e:later", "e:edge"]


@pytest.mark.spec("ARBORA-WORLD-R006")
def test_rollup_counts_every_class_and_estimates() -> None:
    rows: dict[str, list[tuple[str, Mapping[str, Any]]]] = {
        "Fix": [
            ("f1", {"estimateKind": "observed", "observedAt": 1733443200}),
            ("f2", {}),
            ("f3", {"estimateKind": "estimated"}),
            ("f4", {"estimateKind": "weird"}),
        ],
        "Aircraft": [],
    }
    layers = {layer["class"]: layer for layer in queries.rollup_of(rows)}
    assert layers["Fix"]["count"] == 4
    # An unrecognised kind reads unreported, never a new kind and never observed.
    assert layers["Fix"]["estimate_kinds"] == {
        "observed": 1,
        "estimated": 1,
        "derived": 0,
        "unreported": 2,
    }
    assert layers["Fix"]["latest_observed_at"] == "2024-12-06T00:00:00+00:00"
    # The census names every class, empty included.
    assert layers["Aircraft"]["count"] == 0
    assert layers["Aircraft"]["estimate_kinds"]["unreported"] == 0
    assert [layer["class"] for layer in queries.rollup_of(rows)] == ["Aircraft", "Fix"]


@pytest.mark.spec("ARBORA-WORLD-R008")
def test_unreported_estimates_never_claim_observed() -> None:
    item = queries.item_of("f1", "Fix", {"geoLatitude": 52.52, "geoLongitude": 13.405})
    assert item["estimateKind"] == "unreported"
    assert item["observedAt"] is None
    assert item["source"] is None
    assert item["name"] is None
    # The graph's value is served as it is, normalised only in case.
    assert (
        queries.item_of("f2", "Fix", {"estimateKind": "Observed"})["estimateKind"]
        == "observed"
    )
    # A fact whose coordinates do not read serves no point.
    pointless = queries.item_of(
        "p1", "Place", {"name": "Nowhere", "geoLatitude": "abc"}
    )
    assert pointless["geoLatitude"] is None
    assert pointless["geoLongitude"] is None
