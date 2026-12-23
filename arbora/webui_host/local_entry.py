"""The ``local_entry`` the web page's host asks in the mode without sign-in."""

from __future__ import annotations

from typing import Any

from arbora.security import anonymous
from arbora.security.local_access import LocalSecretRequired
from arbora.security.local_exchange import answer_exchange

__all__ = ["LocalEntry"]


class LocalEntry:
    """Who is asking, and the exchange of a one-time code for a page session."""

    def __init__(self, port: int) -> None:
        self._port = port

    async def person(self, scope: Any) -> Any:
        """The one local person, for a request that proves itself."""
        from overstory.people import Person, PersonRefused

        try:
            admission = anonymous.validate_request(scope)
        except LocalSecretRequired as exc:
            sentence = (
                f"This page needs a new address. Run: arbora open --port {self._port}"
            )
            raise PersonRefused(401, exc.code, sentence) from None
        except (PermissionError, ValueError, UnicodeError):
            refusal = "This request is not from this computer's arbora page."
            raise PersonRefused(403, "ANONYMOUS_REQUEST_DENIED", refusal) from None
        session = anonymous.person_session(admission)
        return Person(
            actor_id=anonymous.PRINCIPAL,
            subject=anonymous.PRINCIPAL,
            tenant_id=anonymous.TENANT,
            roles=tuple(sorted(session.scopes)),
            human=True,
        )

    async def exchange(self, scope: Any, receive: Any, send: Any) -> bool:
        return await answer_exchange(scope, receive, send)
