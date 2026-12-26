"""One sign-in of a person at a third-party provider, as a state machine (ARBORA-IDENTITY-R059.1).

A person leaves arbora's page for the provider and comes back with an answer. The sign-in
moves only for the browser and the person who began it. Whoever else presents its address
changes nothing, so nobody can end another person's sign-in.
"""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import Mapping
from dataclasses import dataclass, replace
from enum import StrEnum
from types import MappingProxyType

__all__ = [
    "CONNECT_EDGES",
    "FINAL",
    "INITIAL",
    "OPEN_FOR_MS",
    "SENTENCES",
    "ConnectEvent",
    "ConnectRefused",
    "ConnectSignIn",
    "ConnectState",
    "ConnectTransitionRefused",
    "Returned",
    "event_of",
    "moved",
    "way_of",
]

#: From the click to the answer of the provider.
OPEN_FOR_MS = 300_000


class ConnectState(StrEnum):
    OPEN = "open"
    EXCHANGING = "exchanging"
    CONNECTED = "connected"
    REFUSED = "refused"
    EXPIRED = "expired"
    FAILED = "failed"


class ConnectEvent(StrEnum):
    RETURNED = "returned"
    DECLINED = "declined"
    TOO_LATE = "too_late"
    STORED = "stored"
    NOT_STORED = "not_stored"


_S, _E = ConnectState, ConnectEvent

INITIAL = _S.OPEN
FINAL = frozenset({_S.CONNECTED, _S.REFUSED, _S.EXPIRED, _S.FAILED})

#: Every legal move. ``returned`` is taken before the code is sent, so a code is sent once.
CONNECT_EDGES: Mapping[tuple[ConnectState, ConnectEvent], ConnectState] = (
    MappingProxyType(
        {
            (_S.OPEN, _E.RETURNED): _S.EXCHANGING,
            (_S.OPEN, _E.DECLINED): _S.REFUSED,
            (_S.OPEN, _E.TOO_LATE): _S.EXPIRED,
            (_S.EXCHANGING, _E.STORED): _S.CONNECTED,
            (_S.EXCHANGING, _E.NOT_STORED): _S.FAILED,
        }
    )
)

#: What the person reads. No sentence holds a value of the request.
SENTENCES: Mapping[str, str] = MappingProxyType(
    {
        "STATE_MISMATCH": "This sign-in was used already, or it began in another browser "
        "or for another person. Start again from arbora.",
        "INPUT_TIMEOUT": "This sign-in took too long. Start again from arbora.",
        "INTERACTION_REQUIRED": "The provider ended the sign-in. Nothing was connected.",
    }
)


class ConnectRefused(PermissionError):
    """The answer connects nothing. The text holds no part of the answer."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code
        self.sentence = SENTENCES[code]


class ConnectTransitionRefused(RuntimeError):
    """An event that the state does not accept; nothing changes."""

    code = "CONNECT_TRANSITION_ILLEGAL"

    def __init__(self, state: ConnectState, event: ConnectEvent) -> None:
        self.from_state, self.event = state, event
        super().__init__(f"{self.code}: from_state={state.value} event={event.value}")


@dataclass(frozen=True, slots=True)
class ConnectSignIn:
    """What arbora keeps of one sign-in while the person is at the provider."""

    server: str
    tenant: str
    person: str
    #: The hash of the cookie of the browser that began, never the cookie.
    cookie_sha256: str
    issuer: str
    #: The provider's metadata says that its answer names the issuer.
    issuer_promised: bool
    began_ms: int
    state: ConnectState = INITIAL


@dataclass(frozen=True, slots=True)
class Returned:
    """What came back: who brings it, and what of the provider's answer decides the move."""

    tenant: str
    person: str
    cookie_sha256: str
    #: ``iss`` of the answer; ``None`` when the provider did not send it.
    issuer: str | None
    #: The answer has a code and no error.
    has_code: bool
    #: The last part of the address to which the browser came back.
    way: str


def _same(kept: str, brought: str) -> bool:
    return bool(kept) and hmac.compare_digest(kept.encode(), brought.encode())


def _is_theirs(kept: ConnectSignIn, back: Returned) -> bool:
    """The same browser and person as at the start, at the return address of the provider.

    A provider that does not name itself is known by that address alone: it sends its code
    only to the one that is registered there, so a code of one provider never goes to
    another one.
    """
    pairs = (
        (way_of(kept.issuer), back.way),
        (kept.cookie_sha256, back.cookie_sha256),
        (kept.tenant, back.tenant),
        (kept.person, back.person),
    )
    return all(_same(mine, theirs) for mine, theirs in pairs)


def way_of(issuer: str) -> str:
    """The last part of the return address of ``issuer``: each provider has its own."""
    return hashlib.sha256(issuer.encode()).hexdigest()


def _is_from_the_provider(kept: ConnectSignIn, back: Returned) -> bool:
    """The issuer as RFC 9207 has it: compared when sent, demanded when promised."""
    if back.issuer is None:
        return not kept.issuer_promised
    # One provider writes itself with a slash at the end in one place and without in another.
    return _same(kept.issuer.rstrip("/"), back.issuer.rstrip("/"))


def event_of(kept: ConnectSignIn, back: Returned, now_ms: int) -> ConnectEvent:
    """What an answer means for the sign-in that waits.

    Raises:
        ConnectRefused: the answer is not for this sign-in, and the sign-in stays as it is.
    """
    belongs = _is_theirs(kept, back) and _is_from_the_provider(kept, back)
    if kept.state is not INITIAL or not belongs:
        raise ConnectRefused("STATE_MISMATCH")
    if not 0 <= now_ms - kept.began_ms < OPEN_FOR_MS:
        return ConnectEvent.TOO_LATE
    return ConnectEvent.RETURNED if back.has_code else ConnectEvent.DECLINED


def moved(kept: ConnectSignIn, event: ConnectEvent) -> ConnectSignIn:
    """The one way in which a sign-in changes its state."""
    after = CONNECT_EDGES.get((kept.state, event))
    if after is None:
        raise ConnectTransitionRefused(kept.state, event)
    return replace(kept, state=after)
