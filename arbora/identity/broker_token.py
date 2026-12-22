"""The token of the identity broker: fetched, held and renewed (ARBORA-IDENTITY-R026.10).

The host names the broker's client by an id and a secret reference. One holder per host
asks the issuer with the same grant as the process's own token. The provider renews the
token before it ends and lets every waiting login share one request. This module adds what
a login needs while the issuer is away: a pause that grows after each failed request, and
the held token for as long as it is valid. No token or secret leaves in an error or a log.
"""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

from .engine import IdentityUnavailable

__all__ = ["BrokerToken", "BrokerUnavailable", "broker_client", "broker_token"]

logger = logging.getLogger(__name__)

#: The longest one request to the issuer may take, in seconds.
_REQUEST_TIMEOUT_S = 10.0
#: The pause after the first failed request and its upper limit, in seconds.
_FIRST_PAUSE_S = 1.0
_LONGEST_PAUSE_S = 60.0


#: The readiness reasons: the issuer does not answer, or it refuses the broker's client.
PROVIDER_UNAVAILABLE = "IDENTITY_PROVIDER_UNAVAILABLE"
CLIENT_REFUSED = "IDENTITY_BROKER_CLIENT_REFUSED"


class BrokerUnavailable(IdentityUnavailable):
    """No valid broker token now; ``reason`` says why. A later login may work."""

    def __init__(self, reason: str = PROVIDER_UNAVAILABLE) -> None:
        super().__init__(f"sign-in is unavailable: {reason}")
        self.reason = reason


def _reason(error: Exception) -> str:
    """Whether the issuer answered and refused the client, or did not serve a token."""
    from scion_sdk.http.errors import HttpUnauthorizedError

    refused = isinstance(error.__cause__, HttpUnauthorizedError)
    return CLIENT_REFUSED if refused else PROVIDER_UNAVAILABLE


class BrokerToken:
    """One broker token for the whole host."""

    def __init__(
        self,
        client: Mapping[str, Any],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        from arbora.security.request_identity import client_credentials_config

        try:
            self._client = client_credentials_config(client)
        except ValueError:
            raise IdentityUnavailable(
                "the identity broker's client settings are not valid"
            ) from None
        self._clock = clock
        self._lock = threading.Lock()
        self._provider: Any = None
        self._held = ""
        self._failures = 0
        self._retry_at = 0.0
        self._fault = PROVIDER_UNAVAILABLE

    async def __call__(self) -> str:
        """The current token, or :class:`BrokerUnavailable`."""
        return await asyncio.to_thread(self.get)

    @property
    def retry_due(self) -> bool:
        """Whether the pause after a failed request is over."""
        return self._clock() >= self._retry_at

    def get(self) -> str:
        """The current token; one request at a time, and none during a pause."""
        from scion_sdk.auth.tokens import TokenRequestError

        with self._lock:
            if self.retry_due:
                try:
                    return self._fetch()
                except (TokenRequestError, ValueError, RuntimeError) as error:
                    self._pause(error)
            return self._valid_held()

    def _fetch(self) -> str:
        from arbora.security.request_identity import client_credentials_provider

        if self._provider is None:
            self._provider = client_credentials_provider(
                self._client, timeout_seconds=_REQUEST_TIMEOUT_S
            )
        self._held = self._provider.get_token()
        self._failures, self._retry_at = 0, 0.0
        return self._held

    def _pause(self, error: Exception) -> None:
        pause = min(_FIRST_PAUSE_S * 2**self._failures, _LONGEST_PAUSE_S)
        self._failures = min(self._failures + 1, 16)
        self._retry_at = self._clock() + pause
        self._fault = _reason(error)
        logger.warning(
            "the identity broker's token could not be fetched (%s, %s); "
            "next try in %.0f s",
            self._fault,
            type(error).__name__,
            pause,
        )

    def _valid_held(self) -> str:
        """The token of the last good answer while it is valid."""
        from arbora.security.client_credentials import unverified_claims

        expires = unverified_claims(self._held).get("exp") if self._held else None
        if isinstance(expires, int | float) and expires > time.time():
            return self._held
        raise BrokerUnavailable(self._fault)


def broker_client(config: Any) -> dict[str, str] | None:
    """Where and as whom the broker's token is fetched; ``None`` without a broker.

    The endpoint and the issuer are those of the process's own token unless the broker
    names an endpoint of its own.
    """
    from arbora.security.settings import security_settings

    client_id = _text(config.identity_broker_client_id)
    secret_ref = _text(config.identity_broker_client_secret_ref)
    if not client_id and not secret_ref:
        return None
    settings = security_settings(config)
    _require_a_client_of_its_own(client_id, secret_ref, settings)
    own = settings.kg_identity_oauth2 or {}
    return {
        **_endpoint(_text(config.identity_broker_token_url), own, settings),
        "client_id": client_id,
        "client_secret_ref": secret_ref,
        "audience": _text(settings.auth_jwt_audience),
    }


def _text(value: Any) -> str:
    return str(value or "").strip()


def _require_a_client_of_its_own(
    client_id: str, secret_ref: str, settings: Any
) -> None:
    if not client_id or not secret_ref:
        raise IdentityUnavailable(
            "the identity broker needs a client id and a secret reference"
        )
    if client_id in _other_own_clients(settings):
        raise IdentityUnavailable(
            "the identity broker must not be a client that arbora uses elsewhere"
        )


def _endpoint(explicit: str, own: Mapping[str, Any], settings: Any) -> dict[str, str]:
    """The token endpoint, or the issuer that names it."""
    token_url = explicit or _text(own.get("token_url"))
    if token_url:
        return {"token_url": token_url}
    return {"issuer": _text(own.get("issuer") or settings.auth_jwt_issuer)}


def _other_own_clients(settings: Any) -> set[str]:
    """The clients of the process identity and of the calls to connectors."""
    from arbora.security.client_credentials import outbound_client

    own = settings.kg_identity_oauth2 or {}
    return {str(own.get("client_id") or ""), outbound_client()[0]}


def broker_token(config: Any) -> BrokerToken | None:
    """The host's one broker token, shared by the web sign-in and the A2A door."""
    client = broker_client(config)
    if client is None:
        return None
    return config.owned("identity_broker_token", lambda: BrokerToken(client))
