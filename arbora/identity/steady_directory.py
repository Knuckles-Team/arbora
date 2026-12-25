"""A short fault of the engine does not turn a person away (ARBORA-IDENTITY-R063).

Each request asks the engine who the person is and what they may do now. One read that
the engine was too busy for ended the whole request. A read changes nothing, so it is
sent again within a bound. An answer of the engine is an answer: a refusal, an unknown
person or a session that ended is never asked again.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from arbora.security.people import Directory
from arbora.security.token_age import Cutoff

from .engine import IdentityUnavailable

__all__ = ["PAUSES_S", "WITHIN_S", "SteadyDirectory"]

logger = logging.getLogger(__name__)

#: The waits before the second, third and fourth try.
PAUSES_S = (0.05, 0.2, 0.5)
#: No further try begins later than this after the first one.
WITHIN_S = 4.0
#: The engine's answer for a request that it did not take.
_NOT_TAKEN = "BUSY"

_Send = Callable[[], Awaitable[Any]]
_Again = Callable[[BaseException], bool]


def _code(fault: BaseException) -> str:
    return str(getattr(fault, "code", "") or "")


def not_taken(fault: BaseException) -> bool:
    """Whether the engine says that it did not begin; then a write may be sent again."""
    return _code(fault) == _NOT_TAKEN


def is_short(fault: BaseException) -> bool:
    """Whether a read may succeed a moment later."""
    unclear = isinstance(fault, OSError | IdentityUnavailable) and not _code(fault)
    return unclear or not_taken(fault)


class SteadyDirectory:
    """A directory whose short faults are repeated, and each fault is named in the log."""

    def __init__(
        self,
        inner: Directory,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
    ) -> None:
        self._inner, self._clock, self._sleep = inner, clock, sleep

    async def _ask(self, what: str, send: _Send, again: _Again = is_short) -> Any:
        began = self._clock()
        for number, pause in enumerate((*PAUSES_S, None), 1):
            started = self._clock()
            try:
                return await send()
            except PermissionError:  # an answer about the person, and no fault
                raise
            except (RuntimeError, OSError) as fault:
                late = pause is None or self._clock() - began + pause > WITHIN_S
                last = late or not again(fault)
                self._report(what, fault, number, started, last)
                if last:
                    raise
            await self._sleep(pause or 0)
        raise AssertionError("the last try returns or raises")

    def _report(
        self, what: str, fault: BaseException, number: int, started: float, last: bool
    ) -> None:
        logger.warning(
            "engine request %s for a person failed: %s %s, try %d, after %d ms, %s",
            what,
            type(fault).__name__,
            _code(fault) or "without a code",
            number,
            round((self._clock() - started) * 1000),
            "given up" if last else "asked again",
        )

    # -- reads --------------------------------------------------------------------------

    async def session_holder(self, secret: str) -> str | None:
        found: str | None = await self._ask(
            "session.resolve", lambda: self._inner.session_holder(secret)
        )
        return found

    async def linked(self, idp_id: str, subject: str) -> str | None:
        found: str | None = await self._ask(
            "idp.resolve_link", lambda: self._inner.linked(idp_id, subject)
        )
        return found

    async def current(self, principal: str) -> Any:
        return await self._ask("user.present", lambda: self._inner.current(principal))

    async def cutoff(self, principal: str) -> Cutoff:
        found: Cutoff = await self._ask(
            "token.cutoff", lambda: self._inner.cutoff(principal)
        )
        return found

    # -- writes: again only when the engine says that it did not begin ------------------

    async def _write(self, what: str, send: _Send) -> Any:
        return await self._ask(what, send, not_taken)

    async def sign_in(self, request: Mapping[str, Any]) -> Mapping[str, Any]:
        return dict(
            await self._write("external_login", lambda: self._inner.sign_in(request))
        )

    async def open_session(self, request: Mapping[str, Any]) -> Mapping[str, Any]:
        return dict(
            await self._write(
                "external_login", lambda: self._inner.open_session(request)
            )
        )

    async def end_session(self, secret: str) -> None:
        await self._write("session.revoke", lambda: self._inner.end_session(secret))

    async def end_tokens(self, principal: str, to: Cutoff) -> None:
        await self._write("token.end", lambda: self._inner.end_tokens(principal, to))

    async def record(
        self, principal: str, before: str, after: str, note: str = ""
    ) -> None:
        # Two entries belong together, so a second try could write the first one twice.
        await self._ask(
            "audit.append",
            lambda: self._inner.record(principal, before, after, note),
            lambda fault: False,
        )
