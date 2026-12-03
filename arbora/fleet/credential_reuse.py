"""The fleet-owned scoped credential reuse of remote OAuth connectors (ARBORA-IDENTITY-R023.2).

One holder per fleet. The composition root binds the ports once (:func:`bind_credential_reuse`);
the multiplexer's remote-child connect is the production caller of :meth:`CredentialReuse.bearer`
for a connector entry that declares a ``credential_owner``. An unbound holder refuses
``PROVIDER_UNAVAILABLE`` and a process or shared credential never stands in.
"""

from __future__ import annotations

import functools
import threading
from collections.abc import Mapping
from typing import Any

from arbora.access.credential_use import (
    CredentialRefusal,
    CredentialRefused,
    CredentialUseRequest,
    resolve_credential,
)
from arbora.core.environment import read_env
from arbora.core.settings import RuntimeConfig

__all__ = ["CredentialReuse", "bind_credential_reuse"]

#: The ``fleet.call`` operation a connect for a reused credential stands for.
CONNECT_OPERATION = "connect"


class CredentialReuse:
    """Bound once by the composition root; read by the remote-child connect."""

    __slots__ = ("_lock", "_ports")

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ports: Any = None

    def bind(self, ports: Any) -> None:
        with self._lock:
            self._ports = ports

    @property
    def bound(self) -> bool:
        return self._ports is not None

    async def bearer(
        self, caller: Any, cfg: Mapping[str, Any], url: str, provider: Any
    ) -> dict[str, str]:
        """The ``Authorization`` header of the reused credential, or raise a refusal.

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
        record = await resolve_credential(request, ports)
        token = record.get("access_token") or record.get("access")
        if not isinstance(token, str) or not token:
            raise CredentialRefused(CredentialRefusal.MISSING)
        return {"Authorization": f"Bearer {token}"}


def _configured_vault() -> Any:
    """The host secret store, or ``None`` when no store is configured."""
    if not read_env("SECRETS_VAULT_URL"):
        return None
    from arbora.security.secrets import create_secrets_client

    return create_secrets_client()


def _vault_for(ask: Any, vault: Any) -> Any:
    """The store the ports bind: none without an engine decision seam."""
    if ask is None:
        return None
    return vault if vault is not None else _configured_vault()


def bind_credential_reuse(
    fleet: Any,
    invocation: Any,
    *,
    vault: Any = None,
    providers: Any = None,
) -> bool:
    """Bind the fleet's reuse ports from the served invocation; ``False`` without an engine.

    Without a ``vault`` and without a configured secret store (``SECRETS_VAULT_URL``)
    nothing binds and the fleet's credential bearer stays unbound, so a no-auth
    sandbox boots without the vault client library.

    ``invocation.decide_ask`` is the engine ``Decide`` seam of the host, ``vault`` the host
    secret store and ``providers(provider_id)`` the declared provider block.
    """
    ask = getattr(invocation, "decide_ask", None)
    vault = _vault_for(ask, vault)
    if vault is None:
        return False
    from arbora.access.host_ports import credential_ports_for_host
    from arbora.fleet.credential_bridge import BrokerPkceBridge

    if providers is None:
        providers = functools.partial(_declared_provider, config=fleet.config)
    bridge = BrokerPkceBridge(fleet.oauth_brokers, providers)
    fleet.credentials.bind(credential_ports_for_host(ask, vault, broker=bridge))
    return True


def _declared_provider(
    provider_id: str, config: RuntimeConfig
) -> Mapping[str, Any] | None:
    entries = config.remote_oauth_providers or ()
    for entry in entries:
        if isinstance(entry, Mapping) and entry.get("provider_id") == provider_id:
            return entry
    return None
