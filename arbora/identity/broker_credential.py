"""The one identity broker of the host (ARBORA-IDENTITY-R026.9).

Every engine ``external_login`` is a broker operation: the engine accepts it only from a
direct service identity that holds exactly ``identity:authenticate``. The host fetches one
such token with ``IDENTITY_BROKER_CLIENT_ID`` and renews it (``broker_token``); the web UI
and A2A share it. It must be a different principal from the process identity;
``IdentityBroker`` checks that on every use, so after every renewal too, and
:func:`check_identity_broker` runs the same check once at boot. An issuer that does not
answer stops no boot: the readiness says that nobody can sign in, and arbora tries again.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Callable, Iterator
from typing import Any

from arbora.security.key_cache import JwksCache

from .broker_token import BrokerToken, BrokerUnavailable, broker_token
from .browser_broker import ConfiguredBrowserBroker
from .engine import IdentityUnavailable

__all__ = [
    "BROKER_REQUIRED",
    "PROCESS_IDENTITY_UNAVAILABLE",
    "IdentityBroker",
    "check_identity_broker",
    "identity_broker",
]


class IdentityBroker:
    """The broker's verified claims, freshly resolved for each call; never cached."""

    def __init__(
        self,
        token: BrokerToken,
        *,
        audience: str,
        keys: JwksCache,
        session: Callable[[], Any],
    ) -> None:
        self._token = token
        self._fault: str | None = None
        self._recheck: asyncio.Task[None] | None = None
        self._audience = audience
        self._keys = keys
        self._session = session

    def _process(self) -> Any:
        process = self._session()
        if process is None:
            raise IdentityUnavailable(PROCESS_IDENTITY_UNAVAILABLE)
        return process

    def process_claims(self) -> dict[str, Any]:
        """The verified claims of the host's own process, for a read as the process."""
        return dict(self._process().engine_verified_context())

    async def __call__(self) -> dict[str, Any]:
        """The verified claims for one login; the outcome is kept for the readiness."""
        process = self._process()
        with self._noted():
            return await self._verified(process)

    @contextlib.contextmanager
    def _noted(self) -> Iterator[None]:
        try:
            yield
        except IdentityUnavailable as error:
            self._fault = getattr(error, "reason", BROKER_REFUSED)
            raise
        self._fault = None

    async def sign_in_state(self) -> dict[str, str] | None:
        """Why nobody can sign in now, or ``None``; a look after a pause starts a new try."""
        if self._fault is None:
            return None
        idle = self._recheck is None or self._recheck.done()
        if idle and self._token.retry_due:
            self._recheck = asyncio.create_task(self._try_again())
        return {"status": "unavailable", "reason": self._fault}

    async def _try_again(self) -> None:
        try:
            await self()
        except IdentityUnavailable:
            logging.getLogger(__name__).info("sign-in is still unavailable")

    async def _verified(self, process: Any) -> dict[str, Any]:
        broker = ConfiguredBrowserBroker(
            self._token,
            tenant=str(process.tenant),
            audience=self._audience,
            process_claims=process.engine_verified_context,
            keys=self._keys,
        )
        return await broker()


def identity_broker(config: Any, keys: JwksCache, session: Callable[[], Any]) -> Any:
    """The host's broker, or ``None`` when no credential is configured."""
    token = broker_token(config)
    if token is None:
        return None
    return IdentityBroker(
        token,
        audience=str(config.auth_jwt_audience or ""),
        keys=keys,
        session=session,
    )


BROKER_REQUIRED = "IDENTITY_BROKER_REQUIRED"
#: The readiness reason for a token that is not a broker's.
BROKER_REFUSED = "IDENTITY_BROKER_REFUSED"
#: No process identity is bound (the host starts or stops), so no login is brokered.
PROCESS_IDENTITY_UNAVAILABLE = "PROCESS_IDENTITY_UNAVAILABLE"


async def check_identity_broker(broker: Any, *, external: bool = False) -> None:
    """Refuse to boot without the broker an external store needs, or with a bad one.

    ``external`` is true when an external identity provider is configured: every login is
    then an ``external_login``, so the credential is required, not discovered by a failing
    call. A broker that is the process principal or holds more scope is refused too. An
    issuer that does not answer is no such fault: the readiness reports it.
    """
    if broker is None:
        if external:
            raise IdentityUnavailable(BROKER_REQUIRED)
        return
    await _check_or_report(broker)


async def _check_or_report(broker: Any) -> None:
    try:
        await broker()
    except BrokerUnavailable as error:
        logging.getLogger(__name__).warning("arbora starts, but %s", error)
