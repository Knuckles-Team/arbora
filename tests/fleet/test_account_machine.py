"""The states of one person's account at one server (ARBORA-IDENTITY-R059.7)."""

from __future__ import annotations

from itertools import product

import pytest

from arbora.fleet.account_machine import (
    ACCOUNT_EDGES,
    USABLE,
    AccountEvent,
    AccountState,
    AccountTransitionRefused,
    account_moved,
)

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R059.7")

_S, _E = AccountState, AccountEvent
_ALWAYS = {_E.SIGNED_IN: _S.CONNECTED, _E.TAKEN_BACK: _S.DISCONNECTED}
_MOVES = {(state, event): after for state in _S for event, after in _ALWAYS.items()} | {
    (_S.CONNECTED, _E.CLAIMED): _S.RENEWING,
    (_S.CONNECTED, _E.ENDED): _S.SIGN_IN_NEEDED,
    (_S.RENEWING, _E.CLAIMED): _S.RENEWING,
    (_S.RENEWING, _E.RENEWED): _S.CONNECTED,
    (_S.RENEWING, _E.REFUSED): _S.SIGN_IN_NEEDED,
    (_S.RENEWING, _E.UNANSWERED): _S.CONNECTED,
}


@pytest.mark.parametrize(("start", "event"), sorted(_MOVES))
def test_each_edge(start: AccountState, event: AccountEvent) -> None:
    assert account_moved(start, event) is _MOVES[start, event]


@pytest.mark.parametrize(("start", "event"), sorted(set(product(_S, _E)) - set(_MOVES)))
def test_each_other_event_is_refused(start: AccountState, event: AccountEvent) -> None:
    with pytest.raises(AccountTransitionRefused) as refused:
        account_moved(start, event)
    assert (refused.value.from_state, refused.value.event) == (start, event)


def test_only_a_sign_in_brings_an_ended_account_back() -> None:
    for ended in set(_S) - USABLE:
        ways = {
            event for (start, event), end in ACCOUNT_EDGES.items() if start is ended
        }
        assert ways == {_E.SIGNED_IN, _E.TAKEN_BACK}
