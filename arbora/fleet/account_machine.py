"""One person's account at one third-party server, as a state machine (ARBORA-IDENTITY-R059.7).

The account is connected by a sign-in and lives as long as its token can be renewed. Many
providers change the refresh token at each use, so only one renewal runs at a time: whoever
takes ``claimed`` sends it, and everybody else waits for what it brings.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType

__all__ = [
    "ACCOUNT_EDGES",
    "USABLE",
    "AccountEvent",
    "AccountState",
    "AccountTransitionRefused",
    "account_moved",
]


class AccountState(StrEnum):
    #: Nobody connected this account yet.
    ABSENT = "absent"
    CONNECTED = "connected"
    #: One renewal is on its way to the provider.
    RENEWING = "renewing"
    #: The token ended and can not be renewed; the person signs in again.
    SIGN_IN_NEEDED = "sign_in_needed"
    #: The person took the connection back; no token is kept.
    DISCONNECTED = "disconnected"


class AccountEvent(StrEnum):
    SIGNED_IN = "signed_in"
    CLAIMED = "claimed"
    RENEWED = "renewed"
    #: The provider said no to the renewal.
    REFUSED = "refused"
    #: The provider did not answer; that is no refusal.
    UNANSWERED = "unanswered"
    #: The token is over and there is nothing to renew it with.
    ENDED = "ended"
    TAKEN_BACK = "taken_back"


_S, _E = AccountState, AccountEvent

#: The states with a token in them.
USABLE = frozenset({_S.CONNECTED, _S.RENEWING})

ACCOUNT_EDGES: Mapping[tuple[AccountState, AccountEvent], AccountState] = (
    MappingProxyType(
        {
            **{(state, _E.SIGNED_IN): _S.CONNECTED for state in _S},
            **{(state, _E.TAKEN_BACK): _S.DISCONNECTED for state in _S},
            (_S.CONNECTED, _E.CLAIMED): _S.RENEWING,
            # The one who claimed it died on the way.
            (_S.RENEWING, _E.CLAIMED): _S.RENEWING,
            (_S.RENEWING, _E.RENEWED): _S.CONNECTED,
            (_S.RENEWING, _E.REFUSED): _S.SIGN_IN_NEEDED,
            (_S.RENEWING, _E.UNANSWERED): _S.CONNECTED,
            (_S.CONNECTED, _E.ENDED): _S.SIGN_IN_NEEDED,
        }
    )
)


class AccountTransitionRefused(RuntimeError):
    """An event that the state does not accept; nothing changes."""

    code = "ACCOUNT_TRANSITION_ILLEGAL"

    def __init__(self, state: AccountState, event: AccountEvent) -> None:
        self.from_state, self.event = state, event
        super().__init__(f"{self.code}: from_state={state.value} event={event.value}")


def account_moved(state: AccountState, event: AccountEvent) -> AccountState:
    """The one way in which an account changes its state."""
    after = ACCOUNT_EDGES.get((state, event))
    if after is None:
        raise AccountTransitionRefused(state, event)
    return after
