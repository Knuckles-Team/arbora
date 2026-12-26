"""The sign-ins that wait for an answer of a provider (ARBORA-IDENTITY-R059.1).

One is kept for each person and server, in the secret store of the installation. A new one
takes the place of the last, so nothing piles up. The store decides between two answers for
the same sign-in, before a code is sent.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, replace
from typing import Any

from arbora.fleet.connect_machine import (
    ConnectEvent,
    ConnectRefused,
    ConnectSignIn,
    ConnectState,
    Returned,
    event_of,
    moved,
)

__all__ = ["Waiting", "WaitingSignIns", "digest"]


def digest(value: str) -> str:
    """What is kept of a cookie or a state: enough to know it again, not to use it."""
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Waiting:
    """One sign-in, and what is needed to end it."""

    sign_in: ConnectSignIn
    state_sha256: str
    verifier: str
    client_id: str
    redirect_uri: str
    scope: str

    def __repr__(self) -> str:
        return f"Waiting({self.sign_in.server}, {self.sign_in.state.value})"


def _to_json(waiting: Waiting) -> str:
    return json.dumps(asdict(waiting), separators=(",", ":"))


def _waiting(raw: str) -> Waiting:
    held = json.loads(raw)
    kept = held["sign_in"]
    sign_in = ConnectSignIn(**{**kept, "state": ConnectState(kept["state"])})
    return Waiting(**{**held, "sign_in": sign_in})


class WaitingSignIns:
    """The one place that changes the state of a sign-in."""

    def __init__(self, kept: Any, now_ms: Callable[[], int]) -> None:
        self._kept, self._now_ms = kept, now_ms

    @staticmethod
    def _key(tenant: str, person: str, server: str) -> str:
        return "connect-sign-in-" + digest("\n".join((tenant, person, server)))

    def _key_of(self, waiting: Waiting) -> str:
        kept = waiting.sign_in
        return self._key(kept.tenant, kept.person, kept.server)

    def put(self, waiting: Waiting) -> None:
        self._kept.set(self._key_of(waiting), _to_json(waiting))

    def drop(self, tenant: str, person: str, server: str) -> None:
        self._kept.delete(self._key(tenant, person, server))

    def take(self, server: str, state: str, back: Returned) -> Waiting:
        """The sign-in that ``back`` answers, after its move; only one caller gets it.

        Raises:
            ConnectRefused: nothing waits for this answer, or it is over. The sign-in of
                somebody else stays as it is.
        """
        raw = self._kept.look(self._key(back.tenant, back.person, server))
        if raw is None:
            raise ConnectRefused("STATE_MISMATCH")
        waiting = _waiting(raw)
        if not hmac.compare_digest(waiting.state_sha256, digest(state)):
            raise ConnectRefused("STATE_MISMATCH")
        event = event_of(waiting.sign_in, back, self._now_ms())
        after = replace(waiting, sign_in=moved(waiting.sign_in, event))
        if not self._kept.compare_and_set(self._key_of(waiting), raw, _to_json(after)):
            raise ConnectRefused("STATE_MISMATCH")
        if event is ConnectEvent.RETURNED:
            return after
        self._kept.delete(self._key_of(after))
        codes = {ConnectEvent.TOO_LATE: "INPUT_TIMEOUT"}
        raise ConnectRefused(codes.get(event, "INTERACTION_REQUIRED"))

    def end(self, waiting: Waiting, event: ConnectEvent) -> ConnectSignIn:
        """The last move; the sign-in is kept no longer."""
        done = moved(waiting.sign_in, event)
        # A newer sign-in of the same person can stand here by now.
        key, mine = self._key_of(waiting), _to_json(waiting)
        ended = _to_json(replace(waiting, sign_in=done, verifier=""))
        if self._kept.compare_and_set(key, mine, ended):
            self._kept.delete(key)
        return done
