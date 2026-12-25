"""The states of one sign-in at a third-party provider (ARBORA-IDENTITY-R059.1)."""

from __future__ import annotations

from dataclasses import replace
from itertools import product
from typing import Any

import pytest

from arbora.fleet.connect_machine import (
    CONNECT_EDGES,
    FINAL,
    OPEN_FOR_MS,
    SENTENCES,
    ConnectEvent,
    ConnectRefused,
    ConnectSignIn,
    ConnectState,
    ConnectTransitionRefused,
    Returned,
    event_of,
    moved,
    way_of,
)

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R059.1")

ISSUER = "https://login.example"
KEPT = ConnectSignIn("notes", "t1", "usr:1", "c1", ISSUER, False, 1_000)
BACK = Returned("t1", "usr:1", "c1", ISSUER, True, way_of(ISSUER))
_S, _E = ConnectState, ConnectEvent
_MOVES = {
    (_S.OPEN, _E.RETURNED): _S.EXCHANGING,
    (_S.OPEN, _E.DECLINED): _S.REFUSED,
    (_S.OPEN, _E.TOO_LATE): _S.EXPIRED,
    (_S.EXCHANGING, _E.STORED): _S.CONNECTED,
    (_S.EXCHANGING, _E.NOT_STORED): _S.FAILED,
}


@pytest.mark.parametrize(("start", "event"), sorted(_MOVES))
def test_each_edge(start: ConnectState, event: ConnectEvent) -> None:
    after = moved(replace(KEPT, state=start), event)
    assert after == replace(KEPT, state=_MOVES[start, event])


@pytest.mark.parametrize(("start", "event"), sorted(set(product(_S, _E)) - set(_MOVES)))
def test_each_other_event_is_refused(start: ConnectState, event: ConnectEvent) -> None:
    with pytest.raises(ConnectTransitionRefused) as refused:
        moved(replace(KEPT, state=start), event)
    assert (refused.value.from_state, refused.value.event) == (start, event)


def test_a_final_state_has_no_way_out() -> None:
    assert {start for start, _ in CONNECT_EDGES} == set(_S) - FINAL


@pytest.mark.parametrize(
    ("kept", "back", "after_ms", "event"),
    [
        ({}, {}, 0, _E.RETURNED),
        ({}, {}, OPEN_FOR_MS - 1, _E.RETURNED),
        ({}, {}, OPEN_FOR_MS, _E.TOO_LATE),
        ({}, {}, -1, _E.TOO_LATE),
        ({}, {"has_code": False}, 0, _E.DECLINED),
        # A provider that does not promise to name itself may leave it out.
        ({}, {"issuer": None}, 0, _E.RETURNED),
        ({"issuer_promised": True}, {}, 0, _E.RETURNED),
    ],
)
def test_what_an_answer_means(
    kept: Any, back: Any, after_ms: int, event: ConnectEvent
) -> None:
    now = KEPT.began_ms + after_ms
    assert event_of(replace(KEPT, **kept), replace(BACK, **back), now) is event


@pytest.mark.parametrize(
    ("kept", "back"),
    [
        ({}, {"cookie_sha256": "c2"}),
        ({}, {"cookie_sha256": ""}),
        ({"cookie_sha256": ""}, {"cookie_sha256": ""}),
        ({}, {"person": "usr:2"}),
        ({}, {"tenant": "t2"}),
        ({}, {"issuer": "https://other.example"}),
        ({}, {"issuer": ""}),
        # The provider names nobody, and the browser came to the address of another one.
        ({}, {"issuer": None, "way": way_of("https://other.example")}),
        ({}, {"way": way_of("https://other.example")}),
        ({}, {"way": ""}),
        ({"issuer_promised": True}, {"issuer": None}),
        *(({"state": state}, {}) for state in _S if state is not _S.OPEN),
    ],
)
@pytest.mark.parametrize("after_ms", [0, OPEN_FOR_MS])
def test_an_answer_for_another_sign_in_moves_nothing(
    kept: Any, back: Any, after_ms: int
) -> None:
    now = KEPT.began_ms + after_ms
    with pytest.raises(ConnectRefused) as refused:
        event_of(replace(KEPT, **kept), replace(BACK, **back), now)
    assert refused.value.code == "STATE_MISMATCH"
    assert refused.value.sentence == SENTENCES["STATE_MISMATCH"]
