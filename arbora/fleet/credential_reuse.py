"""The fleet-owned scoped credential reuse of connectors with a sign-in (ARBORA-IDENTITY-R023.2).

One holder per fleet. The composition root binds the ports once (:func:`bind_credential_reuse`);
the multiplexer's remote-child connect is the production caller of :meth:`CredentialReuse.account`
for a connector entry that declares a ``credential_owner``. An unbound holder refuses
``PROVIDER_UNAVAILABLE`` and a process or shared credential never stands in.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from arbora.access.credential_use import (
    CredentialRefusal,
    CredentialRefused,
    CredentialUseRequest,
    resolve_credential,
)

__all__ = ["CredentialReuse", "bind_credential_reuse"]

#: The ``fleet.call`` operation a connect for a reused credential stands for.
CONNECT_OPERATION = "connect"

#: The ports for one connector entry; ``refused_revision`` names a token that the server
#: did not take.
Ports = Callable[[Mapping[str, Any], str | None], Any]


class CredentialReuse:
    """Bound once by the composition root; read by the remote-child connect."""

    __slots__ = ("_lock", "_ports")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ports: Ports | None = None

    def bind(self, ports: Ports) -> None:
        with self._lock:
            self._ports = ports

    @property
    def bound(self) -> bool:
        return self._ports is not None

    async def account(
        self,
        caller: Any,
        cfg: Mapping[str, Any],
        url: str,
        provider: Any,
        *,
        refused_revision: str | None = None,
    ) -> Mapping[str, Any]:
        """The ``headers`` and the ``revision`` of the owner's account, or raise a refusal.

        The connector is the admitted catalog entry, the owner is the operator-declared
        ``credential_owner``; no request field names either.
        """
        ports = self._ports
        if ports is None:
            raise CredentialRefused(CredentialRefusal.PROVIDER_UNAVAILABLE)
        request = CredentialUseRequest.from_verified(
            caller,
            {
                "provider": provider.provider_id,
                "audience": url,
                "scopes": tuple(provider.scopes),
                "resource": url,
                "operation": str(cfg.get("tool") or CONNECT_OPERATION),
            },
            connector=str(cfg.get("name", "")),
            owner=str(cfg["credential_owner"]),
        )
        return await resolve_credential(request, ports(cfg, refused_revision))


def _accounts_at(
    brokers: Any, cfg: Mapping[str, Any], refused_revision: str | None
) -> Callable[[CredentialUseRequest], Awaitable[Mapping[str, Any]]]:
    """Reads the owner's account at the server of ``cfg``, renewed where that is needed."""
    from arbora.fleet.account_store import SignInNeeded
    from arbora.fleet.remote_oauth_broker import header_of

    def read(request: CredentialUseRequest) -> Mapping[str, Any]:
        broker = brokers.broker_for(cfg)
        if request.resource != broker.provider.resource_url:
            raise CredentialRefused(CredentialRefusal.REUSE_DENIED)
        key = broker.key_for(request.tenant, request.owner_principal)
        found = broker.account(key, refused_revision=refused_revision)
        return {"headers": header_of(found), "revision": found.grant_revision}

    async def account(request: CredentialUseRequest) -> Mapping[str, Any]:
        try:
            return await asyncio.to_thread(read, request)
        except SignInNeeded:
            raise CredentialRefused(CredentialRefusal.INTERACTION_REQUIRED) from None
        except RuntimeError:
            # The provider or the store does not answer, or the registration has none.
            raise CredentialRefused(CredentialRefusal.PROVIDER_UNAVAILABLE) from None

    return account


def bind_credential_reuse(fleet: Any, invocation: Any) -> bool:
    """Bind the fleet's reuse ports from the served invocation; ``False`` without an engine.

    ``invocation.decide_ask`` is the engine ``Decide`` seam of the host. The accounts are
    those that people connected themselves at the servers of this fleet.
    """
    ask = getattr(invocation, "decide_ask", None)
    if ask is None:
        return False
    from arbora.access.host_ports import credential_ports_for_host

    def ports(cfg: Mapping[str, Any], refused_revision: str | None) -> Any:
        accounts = _accounts_at(fleet.oauth_brokers, cfg, refused_revision)
        return credential_ports_for_host(ask, accounts)

    fleet.credentials.bind(ports)
    return True
