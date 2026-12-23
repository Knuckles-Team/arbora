"""The engine's session behind each browser that is signed in (ARBORA-IDENTITY-R055).

The web interface seals a session into a cookie. It opens one here at the sign-in, asks
here whether it goes on, and ends it here at the sign-out. A copy of the cookie then opens
nothing, on any instance and after a restart.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from arbora.security.key_cache import JwksCache
from arbora.webui_host.person_answers import page_refusals

__all__ = ["BrowserSessions"]

logger = logging.getLogger(__name__)


class BrowserSessions:
    """The three questions of the web interface, answered from the directory of people."""

    def __init__(self, keys: JwksCache) -> None:
        self._keys = keys

    def _people(self) -> Any:
        from arbora.security.people import directory_people

        return directory_people(self._keys.config).directory()

    async def _claims(self, token: str) -> Mapping[str, Any]:
        from arbora.security.bearer import precheck_bearer
        from arbora.security.own_process import NO_REQUEST
        from arbora.security.request_identity import presented_claims

        await precheck_bearer(token, key_cache=self._keys)
        return await presented_claims(self._keys, token, NO_REQUEST, False)

    async def open(self, token: str) -> tuple[str, str]:
        """Open a session for a token issued a moment ago: whose it is, and its secret."""
        with page_refusals():
            return await self._people().open_session(await self._claims(token))

    async def holder(self, secret: str) -> str | None:
        """Whose live session this is; ``None`` when it ended."""
        with page_refusals():
            return await self._people().session_holder(secret)

    async def end(self, secret: str, token: str) -> None:
        """End the session, and the tokens that its person got so far."""
        with page_refusals():
            await self._people().sign_out(secret, await self._claims_left(token))

    async def _claims_left(self, token: str) -> Mapping[str, Any]:
        """The token's claims while it counts; without them the session ends all the same."""
        from arbora.security.auth import TokenValidationError

        try:
            return await self._claims(token)
        except (TokenValidationError, PermissionError, RuntimeError) as fault:
            logger.info("a sign-out came without a valid token", exc_info=fault)
            return {}
