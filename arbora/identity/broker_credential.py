"""The one identity broker of the host (ARBORA-IDENTITY-R026.9).

Every engine ``external_login`` is a broker operation: the engine accepts it only from a
direct service identity that holds exactly ``identity:authenticate``. The host holds one such
credential, named by ``IDENTITY_BROKER_TOKEN_REF`` and used by the web UI and by A2A alike.
It must be a different principal from the process identity; ``IdentityBroker`` checks that
on every use and :func:`check_identity_broker` runs the same check once at boot.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from arbora.security.key_cache import JwksCache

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
        reference: str,
        *,
        audience: str,
        keys: JwksCache,
        session: Callable[[], Any],
    ) -> None:
        self._reference = reference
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
        return dict(self._process().engine_verified_context)

    async def __call__(self) -> dict[str, Any]:
        process = self._process()
        broker = ConfiguredBrowserBroker(
            self._reference,
            tenant=str(process.tenant),
            audience=self._audience,
            process_claims=process.engine_verified_context,
            keys=self._keys,
        )
        return await broker()


def identity_broker(config: Any, keys: JwksCache, session: Callable[[], Any]) -> Any:
    """The host's broker, or ``None`` when no credential is configured."""
    if not config.identity_broker_token_ref:
        return None
    return IdentityBroker(
        str(config.identity_broker_token_ref),
        audience=str(config.auth_jwt_audience or ""),
        keys=keys,
        session=session,
    )


BROKER_REQUIRED = "IDENTITY_BROKER_REQUIRED"
#: No process identity is bound (the host starts or stops), so no login is brokered.
PROCESS_IDENTITY_UNAVAILABLE = "PROCESS_IDENTITY_UNAVAILABLE"


async def check_identity_broker(broker: Any, *, external: bool = False) -> None:
    """Refuse to boot without the broker an external store needs, or with a bad one.

    ``external`` is true when an external identity provider is configured: every login is
    then an ``external_login``, so the credential is required, not discovered by a failing
    call. A broker that is the process principal or holds more scope is refused too.
    """
    if broker is None:
        if external:
            raise IdentityUnavailable(BROKER_REQUIRED)
        return
    await broker()
