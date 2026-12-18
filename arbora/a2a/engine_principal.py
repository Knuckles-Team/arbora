"""The engine principal a verified caller maps to (ARBORA-IDENTITY-R026.9).

The engine assigns every principal's id (``usr:<uuid>``); a verified subject is only the
IdP's name for the person. A run's delegation names the engine principal, so Arbora asks
the engine's identity broker with ``external_login`` for the (IdP, subject) the verified
token names. For a linked subject the engine answers the same id every time and re-syncs
the roles from the token's claims; an unlinked subject the engine refuses is unknown, so
the call fails closed.

The answer is kept in memory for the token's own lifetime and never persisted: the engine
holds the link, Arbora holds no mapping.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from arbora.core.a2a_errors import A2ADelegationUnavailable

__all__ = ["EnginePrincipals", "PRINCIPAL_UNKNOWN", "acting_context"]

#: The closed reason a caller the engine does not know is refused with.
PRINCIPAL_UNKNOWN = "PRINCIPAL_UNKNOWN"

#: Sends one engine ``Identity`` op through the broker client and answers its value.
BrokerSender = Callable[[Mapping[str, Any]], Awaitable[Any]]

_MAX_CACHED = 1024


class EnginePrincipals:
    """Resolve a verified session to the engine principal id, once per token."""

    def __init__(
        self,
        send: BrokerSender,
        *,
        idp_id: str,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._send = send
        self._idp_id = idp_id
        self._clock = clock
        self._lock = threading.Lock()
        self._held: dict[str, tuple[str, float]] = {}

    def _key(self, session: Any) -> str:
        actor = session.actor
        parts = (
            self._idp_id,
            str(session.tenant),
            str(actor.actor_id),
            str(actor.session_ref or ""),
            str(actor.credential_expires_at or ""),
        )
        return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()

    def _cached(self, key: str) -> str | None:
        with self._lock:
            held = self._held.get(key)
            if held is None:
                return None
            principal, expires_at = held
            if self._clock() >= expires_at:
                del self._held[key]
                return None
            return principal

    def _remember(self, key: str, principal: str, expires_at: float) -> None:
        now = self._clock()
        with self._lock:
            if len(self._held) >= _MAX_CACHED:
                for stale in [k for k, (_, at) in self._held.items() if now >= at]:
                    del self._held[stale]
            if len(self._held) < _MAX_CACHED:
                self._held[key] = (principal, expires_at)

    async def resolve(self, session: Any) -> str:
        """The engine principal of the session's verified subject, or refuse closed."""
        actor = session.actor
        key = self._key(session)
        known = self._cached(key)
        if known is not None:
            return known
        claims = {
            "roles": [str(r) for r in actor.roles],
            "groups": [str(g) for g in actor.groups],
        }
        request = {
            "idp_id": self._idp_id,
            "subject": str(actor.actor_id),
            "claims": {name: values for name, values in claims.items() if values},
            "session_token": secrets.token_urlsafe(32),
        }
        try:
            answer = await self._send(
                {"family": "credential", "op": "external_login", "request": request}
            )
        except (RuntimeError, OSError, PermissionError) as error:
            code = str(getattr(error, "code", "") or "")
            raise A2ADelegationUnavailable(code or "IDENTITY_UNAVAILABLE") from None
        principal = _principal_of(answer)
        if principal is None:
            raise A2ADelegationUnavailable(PRINCIPAL_UNKNOWN)
        expiry = actor.credential_expires_at
        if expiry is not None:
            self._remember(key, principal, float(expiry))
        return principal


def acting_context(session: Any, principal: str) -> dict[str, Any]:
    """The verified context of the engine user ``principal`` for one request.

    The user's own session: the engine principal as ``principal``, the one scope the
    delegation needs (``identity:self``; the engine still checks the user's stored roles
    grant it) and no delegation chain, so the request is direct, never delegated.
    """
    claims = dict(session.engine_verified_context())
    claims.update(
        principal=principal, agent_id=principal, scopes=["identity:self"], delegation=[]
    )
    return claims


def _principal_of(answer: Any) -> str | None:
    """The principal id of a successful ``external_login`` answer, else ``None``."""
    value = answer.get("value", answer) if isinstance(answer, Mapping) else answer
    getter = value.get if isinstance(value, Mapping) else None
    outcome = getter("outcome") if getter else getattr(value, "outcome", None)
    principal = (
        getter("principal_id") if getter else getattr(value, "principal_id", None)
    )
    outcome = str(getattr(outcome, "value", outcome))
    if outcome != "ok" or not principal:
        return None
    return str(principal)
