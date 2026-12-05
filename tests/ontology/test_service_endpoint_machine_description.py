"""The service endpoint machine is described in the ontology (ARBORA-DEPLOY-R604.2)."""

from __future__ import annotations

import pyoxigraph as ox
import pytest

from arbora.core.service_endpoints import (
    ENDPOINT_EDGES,
    ENDPOINT_TERMINALS,
    EndpointEvent,
    EndpointState,
)
from tests.ontology.test_credential_lease_machine_description import (
    ARBORA,
    PACK,
    _by_stored_form,
    _rolls_up,
    _select,
    store,
)

MACHINE = f"{ARBORA}ServiceEndpointMachine"
__all__ = ["store"]  # the shared module-scoped fixture


@pytest.mark.spec("ARBORA-DEPLOY-R604.2")
def test_ontology_matches_the_python_edges(store: ox.Store) -> None:
    imports = ox.NamedNode("http://www.w3.org/2002/07/owl#imports")
    assert list(store.quads_for_pattern(None, imports, None)) == []
    assert PACK.exists()
    states = _by_stored_form(store, "arbora:EndpointState")
    assert set(states) == {state.value for state in EndpointState}
    for state in EndpointState:
        assert _rolls_up(store, states[state.value], "State")
        assert _rolls_up(store, states[state.value], "TerminalState") is (
            state in ENDPOINT_TERMINALS
        )
    events = _by_stored_form(store, "arbora:EndpointEvent")
    assert set(events) == {event.value for event in EndpointEvent}
    assert all(_rolls_up(store, cls, "TransitionEvent") for cls in events.values())
    assert _rolls_up(store, f"{ARBORA}EndpointTransitionRefused", "Concept")

    initial = _select(store, f"SELECT ?s WHERE {{ <{MACHINE}> :initialState ?s }}")
    assert initial == [(states["planned"],)]
    rows = _select(
        store,
        """SELECT ?t ?from ?event ?to WHERE {
            ?t rdfs:subClassOf+ arbora:EndpointTransition ;
               :fromState ?from ; :firedBy ?event ; :toState ?to .
        }""",
    )
    described = {(t.removeprefix(f"{MACHINE}_"), f, e, to) for t, f, e, to in rows}
    expected = {
        (
            edge.edge_id,
            states[edge.source.value],
            events[edge.event.value],
            states[edge.target.value],
        )
        for edge in ENDPOINT_EDGES
    }
    assert described == expected and len(described) == 7
