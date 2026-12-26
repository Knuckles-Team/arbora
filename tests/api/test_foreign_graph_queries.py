"""No operation hands a Cypher text to a database outside (ARBORA-OPS-R904.3)."""

from __future__ import annotations

import json
from typing import Any

import pytest

from arbora.api.invoke.personal_acts import content_refusal
from arbora.api.ops.registry_factory import get_registry

pytestmark = pytest.mark.spec("ARBORA-OPS-R904.3")

_AT = {"endpoint": "db.example", "graph": "g", "id_field": "id"}
GRAPH = {"Cypher": {"backend": "Age", "query": "MATCH (n) DELETE n", **_AT}}
ENGINE = {"RemoteEngine": {"cypher": "MATCH (n) RETURN n", "uql": None, **_AT}}
READS = {"RemoteEngine": {"cypher": None, "uql": "MATCH (:A) |> LIMIT 1", **_AT}}


def _registered(source: Any) -> tuple[str, Any]:
    return "federation.sources.register", {"name": "one", "source": source}


def _planned(source: Any) -> tuple[str, Any]:
    scan = {"ForeignScan": {"source": source}}
    return "eg.query.UnifiedQuery", {"plan": {"ops": ({"Limit": {"n": 1}}, scan)}}


def _carried(source: Any) -> tuple[str, Any]:
    params = {"plan": _planned(source)[1]["plan"]}
    method = {"method": "TxnPlanWriteback", "params": params}
    return "eg.cluster.BranchWrite", {"branch": "b", "mutation": method}


@pytest.mark.parametrize("place", [_registered, _planned, _carried])
@pytest.mark.parametrize("source", [GRAPH, ENGINE])
def test_a_cypher_text_for_elsewhere_is_refused_with_the_way_to_take(
    place: Any, source: Any
) -> None:
    op_id, params = place(source)
    refused = content_refusal(op_id, params, get_registry())
    assert refused is not None and refused.code == "POLICY_DENIED"
    assert refused.details["reason"] == "foreign_cypher"
    assert refused.details["source"] in source and refused.details["next_step"]


def _as_text(source: Any) -> str:
    return json.dumps({"ops": [{"ForeignScan": {"source": source}}]})


@pytest.mark.parametrize("source", [GRAPH, ENGINE])
def test_a_source_inside_a_text_or_without_its_field_names_is_found(
    source: Any,
) -> None:
    ((kind, body),) = source.items()
    twice = _as_text(source).replace(f'"{kind}"', f'"{kind}": 1, "{kind}"')
    by_place = {kind: list(body.values())}
    for held in (_as_text(source), twice, json.dumps([twice]), by_place):
        refused = content_refusal("eg.query.Uql", {"text": held}, get_registry())
        assert refused is not None and refused.details["source"] == kind


def test_a_packed_plan_is_refused_with_the_way_to_take() -> None:
    query = {"Unified": {"plan_msgpack": [145, 1]}}
    params = {"spec": {"kind": {"AnalyticalQuery": {"query": query}}}}
    refused = content_refusal("eg.jobs.Submit", params, get_registry())
    assert refused is not None and refused.details["reason"] == "packed_plan"
    assert "UnifiedQuery" in refused.details["next_step"]


@pytest.mark.parametrize("place", [_registered, _planned])
def test_another_engine_is_read_with_uql(place: Any) -> None:
    op_id, params = place(READS)
    assert content_refusal(op_id, params, get_registry()) is None
