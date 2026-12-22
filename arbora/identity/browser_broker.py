"""Freshly verified service authority for native Identity RPCs."""

import asyncio
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from arbora.security.key_cache import JwksCache

from .broker_token import BrokerUnavailable
from .engine import IdentityUnavailable


class ConfiguredBrowserBroker:
    """Never provision a broker, reuse System authority, or cache token material."""

    def __init__(
        self,
        token: Callable[[], Awaitable[str]],
        *,
        tenant: str,
        audience: str,
        process_claims: Any,
        keys: JwksCache,
    ):
        self._token = token
        self._tenant, self._audience = tenant, audience
        self._process_claims = process_claims
        self._keys = keys

    async def _reach_issuer(self) -> str:
        """The current token, with the issuer's keys at hand to check it."""
        from arbora.security import auth
        from arbora.security.settings import security_settings

        token = await self._token()
        uri = security_settings(self._keys.config).auth_jwt_jwks_uri
        if uri:
            try:
                await auth.fetch_jwks(self._keys, str(uri))
            except Exception:
                logging.getLogger(__name__).warning(
                    "the identity provider's keys are unreadable", exc_info=True
                )
                raise BrokerUnavailable from None
        return token

    async def __call__(self) -> dict[str, Any]:
        from arbora.security.actor_context import ActorType
        from arbora.security.request_identity import (
            actor_from_bearer_token,
            mint_graph_session,
        )

        token = await self._reach_issuer()
        try:
            actor = await actor_from_bearer_token(
                token,
                keys=self._keys,
                require_direct_service=True,
                own_process=True,  # fetched by this process, not presented by a caller
            )
            del token
            if actor.actor_type != ActorType.AUTOMATED_SERVICE:
                raise PermissionError("service broker required")
            session = mint_graph_session(actor, self._keys.config)
            claims = session.engine_verified_context()
            process = self._process_claims()
            if (
                claims["principal"] == process["principal"]
                or claims["tenant"] != self._tenant
                or claims["audience"] != self._audience
                or process["tenant"] != self._tenant
                or process["audience"] != self._audience
                or set(claims["scopes"]) != {"identity:authenticate"}
                or claims["delegation"]
            ):
                raise PermissionError("exact distinct service broker required")
            # Native Identity still verifies this managed principal's current
            # role grants on each RPC; verified JWT claims never replace it.
            return claims
        except asyncio.CancelledError:
            raise
        except Exception:
            # Secret adapters may chain private reference/transport exceptions.
            # Neither exception text nor reference/token contents leave here.
            logging.getLogger(__name__).warning(
                "identity authority unavailable", exc_info=True
            )
            raise IdentityUnavailable(
                "configured browser broker authority unavailable"
            ) from None
