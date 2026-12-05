"""The service endpoint machine and its routing rules (ARBORA-DEPLOY-R604.1, R604.3)."""

from __future__ import annotations

import itertools
from typing import Any

import pytest

from arbora.core.service_endpoints import (
    ENDPOINT_EDGES,
    ENDPOINT_INITIAL,
    ENDPOINT_TERMINALS,
    EndpointEvent,
    EndpointState,
    IllegalEndpointTransition,
    routing_violations,
    transition,
)


@pytest.mark.spec("ARBORA-DEPLOY-R604.1")
@pytest.mark.parametrize("edge", ENDPOINT_EDGES, ids=lambda e: e.edge_id)
def test_every_legal_edge_succeeds(edge: Any) -> None:
    assert transition(edge.source, edge.event) is edge.target


@pytest.mark.spec("ARBORA-DEPLOY-R604.1")
def test_every_edge_and_every_refused_pair() -> None:
    assert len(ENDPOINT_EDGES) == 7
    assert ENDPOINT_INITIAL is EndpointState.PLANNED
    assert ENDPOINT_TERMINALS == {EndpointState.RETIRED}
    legal = {(e.source, e.event) for e in ENDPOINT_EDGES}
    refused = [
        pair
        for pair in itertools.product(EndpointState, EndpointEvent)
        if pair not in legal
    ]
    assert len(refused) == 28
    for state, event in refused:
        with pytest.raises(IllegalEndpointTransition) as raised:
            transition(state, event)
        error = raised.value
        assert error.code == "ENDPOINT_TRANSITION_ILLEGAL"
        assert (error.from_state, error.event) == (state, event)
        assert set(error.allowed) == {
            e.event.value for e in ENDPOINT_EDGES if e.source is state
        }
        assert state.value in str(error) and event.value in str(error)


def _entry(name: str, **fields: Any) -> dict[str, Any]:
    base = {
        "name": name,
        "kind": "embedder",
        "state": "serving",
        "state_since": "2026-12-01",
    }
    return {**base, "endpoint": f"http://{name}.invalid/v1", **fields}


def _inv(*entries: dict[str, Any]) -> dict[str, Any]:
    return {
        "homelab": {"hosts": {"h1": {"services": list(entries)}}},
        "notes": {"x": 1},
    }


def _codes(inventory: dict[str, Any]) -> list[str]:
    return [v.code for v in routing_violations(inventory)]


@pytest.mark.spec("ARBORA-DEPLOY-R604.3")
def test_each_routing_rule_reports_its_code() -> None:
    assert (
        routing_violations(
            _inv(_entry("a", role="primary"), _entry("b", role="fallback"))
        )
        == []
    )
    assert routing_violations({"top": 1, "other": {"no": "hosts"}}) == []
    cases = {
        "ROLE_NOT_SERVING": _inv(_entry("a", role="primary", state="draining")),
        "PRIMARY_COUNT": _inv(_entry("a", role="primary"), _entry("b", role="primary")),
        "FALLBACK_COUNT": _inv(
            _entry("a", role="primary"),
            _entry("b", role="fallback"),
            _entry("c", role="fallback"),
        ),
        "SERVING_WITHOUT_ENDPOINT": _inv(_entry("a", endpoint="")),
        "RETIRED_HAS_ENDPOINT": _inv(_entry("a", state="retired")),
        "STATE_UNKNOWN": _inv(_entry("a", state="paused")),
        "ROLE_UNKNOWN": _inv(_entry("a", role="spare")),
        "STATE_SINCE_MISSING": _inv(_entry("a", state_since="")),
    }
    for code, inventory in cases.items():
        assert code in _codes(inventory), code
    no_primary = _inv(_entry("a", role="fallback"))
    assert "PRIMARY_COUNT" in _codes(no_primary)
    separate = _inv(
        _entry("a", role="primary"), _entry("b", kind="reranker", role="primary")
    )
    assert _codes(separate) == []
    no_kind = _inv({"name": "plain", "state": "paused"})
    assert _codes(no_kind) == []
