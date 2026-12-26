"""Every move and every refusal of the start of arbora (ARBORA-HOST-R051.1)."""

from __future__ import annotations

import gc
import itertools
import threading

import pytest

from arbora.observability.runtime_health import collect_health, start_field
from arbora.observability.start_machine import (
    HEALTH_PROBE,
    INITIAL,
    SERVES,
    START_EDGES,
    TERMINALS,
    ArboraStart,
    StartEvent,
    StartState,
    StartTransitionRefused,
    transition,
)
from arbora.observability.state import build_health_state

pytestmark = pytest.mark.spec("ARBORA-HOST-R051.1")
S, E = StartState, StartEvent

#: The moves as people read them; the guard is whether arbora's components are there.
MOVES = {
    (S.COMPOSING, E.ENGINE_ANSWERED): (S.ENGINE_READY, S.ENGINE_READY),
    (S.ENGINE_READY, E.READ_RECORDS): (S.RECORDS_READ, S.RECORDS_READ),
    (S.ENGINE_READY, E.SERVE): (S.SERVING_WITHOUT_RECORDS,) * 2,
    (S.ENGINE_READY, E.PUBLISHED): (S.ENGINE_READY,) * 2,
    (S.RECORDS_READ, E.SERVE): (S.SERVING, S.SERVING),
    (S.RECORDS_READ, E.PUBLISHED): (S.RECORDS_READ,) * 2,
    (S.SERVING_WITHOUT_RECORDS, E.READ_RECORDS): (S.SERVING, S.SERVING),
    (S.SERVING_WITHOUT_RECORDS, E.PUBLISHED): (S.SERVING_WITHOUT_RECORDS,) * 2,
    (S.SERVING, E.ASKED_FLEET): (S.FLEET_ASKED, S.COMPLETE),
    (S.SERVING, E.PUBLISHED): (S.SERVING, S.SERVING),
    (S.FLEET_ASKED, E.PUBLISHED): (S.COMPLETE, S.COMPLETE),
    **{(state, E.STOP): (S.STOPPING,) * 2 for state in S if state not in TERMINALS},
}


@pytest.mark.parametrize(("state", "event"), list(itertools.product(S, E)))
@pytest.mark.parametrize("published", [False, True])
def test_every_pair_moves_or_is_refused(
    state: StartState, event: StartEvent, published: bool
) -> None:
    expected = MOVES.get((state, event))
    if expected is not None:
        assert transition(state, event, published=published) is expected[published]
        return
    with pytest.raises(StartTransitionRefused) as refused:
        transition(state, event, published=published)
    assert (refused.value.from_state, refused.value.event) == (state, event)
    assert refused.value.code == "START_TRANSITION_ILLEGAL"


def test_the_table_has_no_way_out_of_a_terminal_state_and_reaches_every_state() -> None:
    assert not [edge for edge in START_EDGES if edge[0] in TERMINALS]
    assert {INITIAL, *START_EDGES.values()} == set(S) == set(SERVES)


def test_servers_are_served_only_once_their_records_are_read() -> None:
    for state in (S.COMPOSING, S.ENGINE_READY, S.RECORDS_READ, S.STOPPING):
        assert SERVES[state] == ()
    assert "servers_that_answered" not in SERVES[S.SERVING_WITHOUT_RECORDS]
    assert "shipped_agents" not in SERVES[S.FLEET_ASKED]
    assert "shipped_agents" in SERVES[S.COMPLETE]


def test_a_publication_that_ends_beside_the_last_answer_is_not_lost() -> None:
    there: list[bool] = []
    start = ArboraStart(lambda: bool(there))
    for event in (E.ENGINE_ANSWERED, E.READ_RECORDS, E.SERVE):
        start.fire(event)
    assert start.fire(E.ASKED_FLEET) is S.FLEET_ASKED
    there.append(True)
    assert start.tell(E.PUBLISHED)
    assert start.state is S.COMPLETE


@pytest.mark.parametrize("serves", [True, False])
def test_who_waits_for_serving_is_released_by_serving_or_by_the_stop(
    serves: bool,
) -> None:
    start, said = ArboraStart(), []
    start.fire(E.ENGINE_ANSWERED)
    start.fire(E.READ_RECORDS)
    waits = threading.Thread(
        target=lambda: said.append(start.wait_until_fleet_may_be_asked())
    )
    waits.start()
    if serves:
        start.fire(E.SERVE)
    else:
        start.stop()
        start.stop()  # a second stop changes nothing
    waits.join(5)
    assert said == [serves]


def test_a_stopped_start_is_told_nothing_more() -> None:
    start = ArboraStart()
    start.stop()
    assert not start.tell(E.PUBLISHED)
    with pytest.raises(StartTransitionRefused):
        start.fire(E.SERVE)
    assert start.state is S.STOPPING


def test_the_health_report_names_the_state_and_what_it_serves() -> None:
    health, start = build_health_state(), ArboraStart()
    assert start_field(collect_health(health)) == {}
    health.probes.bind(HEALTH_PROBE, start.probe)
    assert start_field(collect_health(health)) == {"start": "composing"}
    assert start.probe()["detail"] == {"state": "composing", "serves": []}


@pytest.mark.spec("ARBORA-HOST-R053.3")
def test_what_the_start_built_is_searched_by_no_later_collection() -> None:
    start = ArboraStart()
    built = [[index] for index in range(200_000)]
    try:
        for event in (E.ENGINE_ANSWERED, E.READ_RECORDS, E.SERVE):
            start.fire(event)
        assert any(thing is built for thing in gc.get_objects())
        assert start.fire(E.ASKED_FLEET) is S.COMPLETE
        assert not any(thing is built for thing in gc.get_objects())
    finally:
        gc.unfreeze()
