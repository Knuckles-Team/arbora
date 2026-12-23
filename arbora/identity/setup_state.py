"""Whether an installation still lacks its first administrator (ARBORA-IDENTITY-R013.6).

The sign-in page may tell a visitor that nobody can sign in yet, and nothing else: no
cause, version, tenant or name. An engine that does not answer says nothing either.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any

__all__ = ["SetupState"]

logger = logging.getLogger(__name__)

_REPORT_EVERY_S = 60.0
_NOT_INITIALIZED = "IDENTITY_NOT_INITIALIZED"


class SetupState:
    """Asks the engine until the store has an administrator, then never again."""

    def __init__(self, client: Any, graph: str) -> None:
        self._client = client
        self._graph = graph
        self._done = False
        self._reported = float("-inf")

    def _level(self) -> int:
        """A warning a minute at most: every visitor of the sign-in page asks this."""
        now = time.monotonic()
        due = now - self._reported >= _REPORT_EVERY_S
        self._reported = now if due else self._reported
        return logging.WARNING if due else logging.DEBUG

    async def answer(self) -> dict[str, bool]:
        """``{"setup_required": True}`` while the store is unclaimed, else nothing."""
        return {"setup_required": True} if await self._unclaimed() else {}

    async def _unclaimed(self) -> bool:
        from medulla.generated.security import send_identity

        if self._done:
            return False
        operation = {"op": {"family": "config", "op": "get"}}
        try:
            async with asyncio.timeout(1):
                await send_identity(self._client, operation, self._graph)
        except Exception as error:  # any other failure tells a stranger nothing
            unclaimed = getattr(error, "code", "") == _NOT_INITIALIZED
            if not unclaimed:
                logger.log(self._level(), "identity store unavailable", exc_info=True)
            return unclaimed
        self._done = True
        return False
