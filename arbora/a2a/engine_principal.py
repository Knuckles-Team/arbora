"""The engine principal a verified caller maps to (ARBORA-IDENTITY-R026.9).

The engine assigns every principal's id (``usr:<uuid>``), and a run's delegation names that
id. A person carries it already: the door that verified their token named them by it
(``arbora.security.people``). A service, or an agent that acts for somebody, has the id that
an administrator linked its subject to. Nobody is created here, and nothing is kept.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from arbora.core.a2a_errors import A2ADelegationUnavailable

__all__ = ["EnginePrincipals", "PRINCIPAL_UNKNOWN", "acting_context"]

#: The closed reason a caller the engine does not know is refused with.
PRINCIPAL_UNKNOWN = "PRINCIPAL_UNKNOWN"


class EnginePrincipals:
    """Resolve a verified session to the engine principal id."""

    def __init__(self, linked: Callable[[str], Awaitable[str | None]]) -> None:
        #: The id an existing link names for a subject; it creates nothing.
        self._linked = linked

    async def resolve(self, session: Any) -> str:
        """The engine principal of the session's caller, or refuse closed."""
        actor = session.actor
        if actor.person_id:
            return str(actor.person_id)
        try:
            principal = await self._linked(str(actor.actor_id))
        except PermissionError as error:
            code = str(getattr(error, "code", "") or "")
            raise A2ADelegationUnavailable(code or "IDENTITY_UNAVAILABLE") from None
        if not principal:
            raise A2ADelegationUnavailable(PRINCIPAL_UNKNOWN)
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
    # A run may start another one, and only the person themself delegates.
    claims.pop("delegation_id", None)
    return claims
