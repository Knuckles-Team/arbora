"""The graph-backed world port: bounded reads, typed refusals, honest shaping.

The engine send is faked at the port's own seam (the same seam the city port
tests drive): every read is ``GetNodesByLabel`` or ``GetNodePropertiesBatch``,
sent as the verified caller, one bounded read per label.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.world import world_ports
from arbora.world.world_ports import GEOSPATIAL_CLASSES, POSITION_LABELS, GraphWorldPort


class _Context:
    """A stand-in invocation context; the fake engine send never reads it."""


def _patch(
    monkeypatch: pytest.MonkeyPatch,
    pages: dict[str, list[tuple[str, dict[str, Any]]]],
    *,
    properties: dict[str, dict[str, Any]] | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    """Patch the port's engine send with recorded fake node reads."""
    by_id = properties or {}
    calls: list[tuple[str, dict[str, Any]]] = []

    async def fake_engine_send(
        context: Any, method: str, params: dict[str, Any], *, idempotent: bool = False
    ) -> Any:
        calls.append((method, dict(params)))
        if method == "GetNodesByLabel":
            return list(pages.get(params["label"], ()))
        if method == "GetNodePropertiesBatch":
            return [(nid, by_id[nid]) for nid in params["node_ids"] if nid in by_id]
        raise AssertionError(f"the world port sends no {method}")

    monkeypatch.setattr(world_ports, "engine_send", fake_engine_send)
    return calls


@pytest.mark.spec("ARBORA-WORLD-R001")
def test_the_port_reads_the_graph_as_the_bound_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _patch(monkeypatch, {})
    asyncio.run(
        GraphWorldPort().bbox(
            tenant="tenant:one",
            west=13.0,
            south=52.0,
            east=14.0,
            north=53.0,
            limit=10,
            context=_Context(),
        )
    )
    # The city port's method set, nothing new.
    assert {method for method, _ in calls} <= {
        "GetNodesByLabel",
        "GetNodePropertiesBatch",
    }
    for method, params in calls:
        if method == "GetNodesByLabel":
            assert set(params) == {"label", "limit"}
            assert params["limit"] == world_ports.LABEL_LIMIT
    # The box reads every positioned label, one bounded read each.
    labels = [
        params["label"] for method, params in calls if method == "GetNodesByLabel"
    ]
    assert labels == list(POSITION_LABELS)


@pytest.mark.spec("ARBORA-WORLD-R002")
def test_bbox_serves_the_box_envelope_and_dedupes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inside = (
        "fix:in:1",
        {
            "geoLatitude": 52.52,
            "geoLongitude": 13.405,
            "observedAt": 1733443200,
            "name": "Berlin fix",
            "estimateKind": "observed",
        },
    )
    outside = ("fix:out:1", {"geoLatitude": 48.85, "geoLongitude": 2.35})
    # A geocoding stream lands a Place's coordinates as latitude/longitude.
    place = (
        "place:berlin",
        {"latitude": "52.52", "longitude": "13.405", "name": "Berlin"},
    )
    _patch(monkeypatch, {"Fix": [inside, outside], "Place": [inside, place]})
    envelope = asyncio.run(
        GraphWorldPort().bbox(
            tenant="tenant:one",
            west=13.0,
            south=52.0,
            east=14.0,
            north=53.0,
            limit=10,
            context=_Context(),
        )
    )
    assert envelope["version"] == 1
    assert envelope["labels"] == list(POSITION_LABELS)
    # One node read under two labels is served once; items order by id.
    assert [item["id"] for item in envelope["items"]] == ["fix:in:1", "place:berlin"]
    assert envelope["total"] == 2
    assert envelope["truncated"] is False
    item = envelope["items"][0]
    assert item["class"] == "Fix"
    assert item["estimateKind"] == "observed"
    assert item["geoLatitude"] == 52.52
    assert item["observedAt"] == "2024-12-06T00:00:00+00:00"


@pytest.mark.spec("ARBORA-WORLD-R002")
def test_bbox_refuses_an_inverted_or_out_of_range_box(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _patch(monkeypatch, {})
    port = GraphWorldPort()
    with pytest.raises(OperationRefused) as inverted:
        asyncio.run(
            port.bbox(
                tenant="tenant:one",
                west=14.0,
                south=52.0,
                east=13.0,
                north=53.0,
                limit=10,
                context=_Context(),
            )
        )
    assert "antimeridian" in inverted.value.details["reason"]
    with pytest.raises(OperationRefused) as flipped:
        asyncio.run(
            port.bbox(
                tenant="tenant:one",
                west=13.0,
                south=53.0,
                east=14.0,
                north=52.0,
                limit=10,
                context=_Context(),
            )
        )
    assert flipped.value.details["reason"] == "south exceeds north"
    # A refusal reads nothing: no engine call left the process.
    assert calls == []


@pytest.mark.spec("ARBORA-WORLD-R003")
def test_nearby_orders_by_distance(monkeypatch: pytest.MonkeyPatch) -> None:
    near = ("fix:near", {"geoLatitude": 52.55, "geoLongitude": 13.42})
    mid = ("fix:mid", {"geoLatitude": 53.0, "geoLongitude": 13.4})
    far = ("fix:far", {"geoLatitude": 55.0, "geoLongitude": 13.4})
    _patch(monkeypatch, {"Fix": [far, mid, near]})
    envelope = asyncio.run(
        GraphWorldPort().nearby(
            tenant="tenant:one",
            latitude=52.5,
            longitude=13.4,
            radius_km=100.0,
            limit=10,
            context=_Context(),
        )
    )
    # Items carry their distance and order by distance then id.
    assert [item["id"] for item in envelope["items"]] == ["fix:near", "fix:mid"]
    distances = [item["distance_km"] for item in envelope["items"]]
    assert distances == sorted(distances)
    assert envelope["center"] == {"latitude": 52.5, "longitude": 13.4}
    assert envelope["radius_km"] == 100.0
    # A zero radius refuses before any read.
    with pytest.raises(OperationRefused) as refused:
        asyncio.run(
            GraphWorldPort().nearby(
                tenant="tenant:one",
                latitude=52.5,
                longitude=13.4,
                radius_km=0.0,
                limit=10,
                context=_Context(),
            )
        )
    assert refused.value.details["reason"].startswith("radius_km outside")


@pytest.mark.spec("ARBORA-WORLD-R004")
def test_track_serves_the_fix_record(monkeypatch: pytest.MonkeyPatch) -> None:
    # The deterministic fix identity puts the mark in the node id.
    first = (
        "D-ABCD:1733443200",
        {
            "geoLatitude": 52.5,
            "geoLongitude": 13.4,
            "observedAt": 1733443200,
            "fixSequence": 1,
            "callsign": "LH123",
        },
    )
    # The same mark on a property path joins the same asset.
    second = (
        "other:1733443260",
        {"registeredMark": "D-ABCD", "observedAt": 1733443260, "fixSequence": 2},
    )
    untimed = ("D-ABCD:untimed", {"registration": "D-ABCD"})
    unrelated = (
        "N999:1733443260",
        {"registeredMark": "N999", "observedAt": 1733443260},
    )
    _patch(monkeypatch, {"Fix": [unrelated, second, first, untimed]})
    envelope = asyncio.run(
        GraphWorldPort().track(tenant="tenant:one", asset="D-ABCD", context=_Context())
    )
    assert envelope["asset"] == "D-ABCD"
    assert envelope["count"] == 3
    # Ordered by observed time; the untimed fix sorts last and is served untimed.
    assert [item["id"] for item in envelope["fixes"]] == [
        "D-ABCD:1733443200",
        "other:1733443260",
        "D-ABCD:untimed",
    ]
    assert envelope["first_seen"] == "2024-12-06T00:00:00+00:00"
    assert envelope["last_seen"] == "2024-12-06T00:01:00+00:00"
    # An asset with no fixes is the empty record, never a refusal.
    empty = asyncio.run(
        GraphWorldPort().track(tenant="tenant:one", asset="GHOST", context=_Context())
    )
    assert empty["count"] == 0
    assert empty["fixes"] == []
    assert empty["first_seen"] is None
    assert empty["last_seen"] is None


@pytest.mark.spec("ARBORA-WORLD-R005")
def test_timeline_serves_the_window(monkeypatch: pytest.MonkeyPatch) -> None:
    # The mapping contract gives an event its occurredAt as a Place link,
    # never a time: an event whose only time-shaped property is occurredAt
    # reads untimed and stays off the timeline.
    quake = (
        "earthquake:one",
        {
            "eventMagnitude": 4.2,
            "occurredAt": "https://knuckles-team.github.io/ontology/core#Place",
        },
    )
    # An event that carries a real time property (validFrom) is served.
    wildfire = (
        "wildfire:one",
        {"eventMagnitude": 3.1, "validFrom": "2024-12-06T00:00:30+00:00"},
    )
    fix_in = ("fix:in", {"observedAt": 1733443250})
    fix_out = ("fix:out", {"observedAt": 1733443400})
    untimed = ("fix:untimed", {"geoLatitude": 1.0, "geoLongitude": 2.0})
    _patch(
        monkeypatch,
        {
            "EarthquakeEvent": [quake],
            "WildfireEvent": [wildfire],
            "Fix": [fix_in, fix_out, untimed],
        },
    )
    envelope = asyncio.run(
        GraphWorldPort().timeline(
            tenant="tenant:one",
            start=1733443200,
            end=1733443300,
            limit=10,
            context=_Context(),
        )
    )
    assert envelope["window"] == {
        "start": "2024-12-06T00:00:00+00:00",
        "end": "2024-12-06T00:01:40+00:00",
    }
    # Ordered by time then id; the window's timed facts only — the event
    # whose occurredAt is a place reads untimed and is never served as timed.
    assert [item["id"] for item in envelope["items"]] == ["wildfire:one", "fix:in"]
    assert envelope["total"] == 2
    assert envelope["truncated"] is False
    # An unparseable bound or an inverted window refuses before any read.
    with pytest.raises(OperationRefused):
        asyncio.run(
            GraphWorldPort().timeline(
                tenant="tenant:one",
                start="nonsense",
                end=1733443300,
                limit=10,
                context=_Context(),
            )
        )
    with pytest.raises(OperationRefused):
        asyncio.run(
            GraphWorldPort().timeline(
                tenant="tenant:one",
                start=1733443300,
                end=1733443200,
                limit=10,
                context=_Context(),
            )
        )


@pytest.mark.spec("ARBORA-WORLD-R006")
def test_rollup_censuses_the_twenty_classes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _patch(
        monkeypatch,
        {
            "Fix": [("f1", {"estimateKind": "observed", "observedAt": 1733443200})],
            "EarthquakeEvent": [("q1", {"eventMagnitude": 4.2})],
        },
    )
    envelope = asyncio.run(
        GraphWorldPort().layers(tenant="tenant:one", context=_Context())
    )
    labels = [
        params["label"] for method, params in calls if method == "GetNodesByLabel"
    ]
    # One bounded read per geospatial-v1 class: the census is the vocabulary.
    assert labels == list(GEOSPATIAL_CLASSES)
    assert len(labels) == 20
    assert envelope["version"] == 1
    assert envelope["classes_total"] == 20
    assert len(envelope["layers"]) == 20
    layers = {layer["class"]: layer for layer in envelope["layers"]}
    assert layers["Fix"]["count"] == 1
    assert layers["Fix"]["estimate_kinds"]["observed"] == 1
    assert layers["Fix"]["latest_observed_at"] == "2024-12-06T00:00:00+00:00"
    # An event whose kind does not read is unreported, never observed.
    assert layers["EarthquakeEvent"]["estimate_kinds"]["unreported"] == 1
    assert layers["Aircraft"]["count"] == 0
    assert envelope["generated_at"] is not None


@pytest.mark.spec("ARBORA-WORLD-R007")
def test_resolve_finds_by_id_then_by_mark(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _patch(
        monkeypatch,
        {"Aircraft": [("D-ABCD:1", {"registeredMark": "D-ABCD", "callsign": "LH123"})]},
        properties={
            "fix:D-ABCD:1733443200": {"labels": ["Fix"], "observedAt": 1733443200}
        },
    )
    port = GraphWorldPort()
    # Identity path one: the entity as a node id, one batch read.
    found = asyncio.run(
        port.resolve(
            tenant="tenant:one", entity="fix:D-ABCD:1733443200", context=_Context()
        )
    )
    assert found["found"] is True
    assert found["node"]["class"] == "Fix"
    assert found["node"]["provenance"] == {
        "tenant": "tenant:one",
        "node": "fix:D-ABCD:1733443200",
        "source": "graph",
    }
    # Identity path two: the mark scan when the id reads as nothing. Path
    # one still probes the entity as an id first; the scan itself is label
    # reads only — the city port's method set, nothing new.
    calls.clear()
    found = asyncio.run(
        port.resolve(tenant="tenant:one", entity="D-ABCD", context=_Context())
    )
    assert found["node"]["id"] == "D-ABCD:1"
    assert found["node"]["class"] == "Aircraft"
    assert calls[0][0] == "GetNodePropertiesBatch"
    assert all(method == "GetNodesByLabel" for method, _ in calls[1:])
    # Neither identity path answers: NOT_FOUND, never an empty node.
    with pytest.raises(OperationRefused) as refused:
        asyncio.run(
            port.resolve(tenant="tenant:one", entity="GHOST", context=_Context())
        )
    assert refused.value.details["reason"] == "unknown entity"


@pytest.mark.spec("ARBORA-WORLD-R007")
def test_resolve_refuses_a_person_labeled_node(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch(
        monkeypatch,
        {},
        properties={
            "person:one": {"labels": ["Person"], "name": "a neighbour"},
            "person:two": {"class": "Person"},
            "fix:D-ABCD:1": {"labels": ["Fix"], "observedAt": 1733443200},
        },
    )
    port = GraphWorldPort()
    # The by-id batch read can be pointed at any node: a Person-labeled
    # node — however it carries the label — is refused as an unknown
    # entity, never served and never named (the port never reads a
    # Person-label node).
    for entity in ("person:one", "person:two"):
        with pytest.raises(OperationRefused) as refused:
            asyncio.run(
                port.resolve(tenant="tenant:one", entity=entity, context=_Context())
            )
        assert refused.value.details["reason"] == "unknown entity"
    # A world-model node on the same path is still served.
    found = asyncio.run(
        port.resolve(tenant="tenant:one", entity="fix:D-ABCD:1", context=_Context())
    )
    assert found["found"] is True
    assert found["node"]["class"] == "Fix"
