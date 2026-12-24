"""No operation hands a Cypher text to a database outside (ARBORA-OPS-R904.3)."""

from __future__ import annotations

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
    refused = content_refusal(*place(source), get_registry())
    assert refused is not None and refused.code == "POLICY_DENIED"
    assert refused.details["reason"] == "foreign_cypher"
    assert refused.details["source"] in source and refused.details["next_step"]


@pytest.mark.parametrize("place", [_registered, _planned])
def test_another_engine_is_read_with_uql(place: Any) -> None:
    assert content_refusal(*place(READS), get_registry()) is None
