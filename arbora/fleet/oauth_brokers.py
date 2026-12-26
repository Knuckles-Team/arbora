"""The connected accounts of one fleet (ARBORA-HOST-R039.2, ARBORA-IDENTITY-R059).

A server whose catalog entry declares an ``oauth_provider`` is called with the account of
the person who asks. The entry is the one source of the provider. The accounts lie where the
installation keeps its secrets; without sign-in and without such a store, in one sealed file.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from functools import partial
from typing import TYPE_CHECKING, Any

from arbora.core.environment import read_env

if TYPE_CHECKING:
    import httpx

    from arbora.fleet.remote_oauth_broker import RemoteOAuthBroker

__all__ = [
    "RemoteOAuthBrokers",
    "answers_per_person",
    "called_as_the_person",
    "chosen_store",
    "oauth_gated",
]

logger = logging.getLogger(__name__)

#: For each step of a request. A renewal has a limit of its own for all of them together.
_ANSWER_WITHIN_S = 10.0
_NOT_CONNECTED = (PermissionError, RuntimeError)


def oauth_gated(cfg: Mapping[str, Any]) -> bool:
    """True when a remote MCP child catalog entry declares a per-principal
    OAuth provider (``oauth_provider``, a ``ProviderDescriptor``-shaped dict).
    ``False`` (including for any malformed value) leaves the existing
    service-credential/static-header path completely unchanged -- validation
    of a truthy value happens in :meth:`RemoteOAuthBrokers.broker_for`, which
    fails closed on a bad admin config rather than silently ignoring it."""
    provider_cfg = cfg.get("oauth_provider")
    return isinstance(provider_cfg, dict) and bool(provider_cfg)


#: Each of these makes a call carry something of the caller's own.
_OF_THE_CALLER = ("requires_actor", "forward_credential", "credential_grant")


def answers_per_person(cfg: Mapping[str, Any] | None) -> bool:
    """Whether a server is called with the caller's credential, so people see different data.

    An unknown server counts as one.
    """
    if cfg is None or oauth_gated(cfg):
        return True
    return any(bool(cfg.get(name)) for name in _OF_THE_CALLER)


def called_as_the_person(catalog: Mapping[str, Any], server: str) -> bool:
    """Whether the catalog names ``server`` as one that is called as the person who asks."""
    return server in catalog and answers_per_person(catalog[server])


def chosen_store() -> Any:
    """The secret store of this installation, else the file of the local person.

    Raises:
        SecretStoreUnanswered: people sign in here, and nobody named a secret store.
    """
    from arbora.security import anonymous
    from arbora.security.secrets import SecretStoreUnanswered, create_secrets_client

    if read_env("SECRETS_VAULT_URL"):
        return create_secrets_client()
    if anonymous.enabled():
        from arbora.security.private_store import PrivateStore

        return PrivateStore()
    raise SecretStoreUnanswered(
        "a connected account needs a secret store: set SECRETS_VAULT_URL"
    )


@contextmanager
def _provider_client(cfg: Mapping[str, Any], config: Any) -> Iterator[httpx.Client]:
    """A client that judges each address after it was looked up, and follows no redirect."""
    from arbora.core.transport import (
        create_http_client,
        resolve_configured_tls_profile,
    )
    from arbora.security.settings import security_settings

    trust = resolve_configured_tls_profile(
        "MCP_CHILD",
        profile_name=str(cfg.get("tls_profile") or "").strip() or None,
        profile_ref=str(cfg.get("tls_profile_ref") or "").strip() or None,
        config=config,
    )
    named = (
        *config.mcp_http_allowed_private_hosts,
        *security_settings(config).oidc_http_allowed_private_hosts,
        *_own_hosts(cfg),
    )
    try:
        with create_http_client(
            timeout=_ANSWER_WITHIN_S,
            verify=trust.ssl_context,
            follow_redirects=False,
            trust_env=False,
            pin_egress=True,
            allowed_private_hosts=named,
        ) as client:
            yield client
    finally:
        trust.cleanup()


def _own_hosts(cfg: Mapping[str, Any]) -> tuple[str, ...]:
    return tuple(map(str, cfg.get("allowed_private_hosts") or ()))


class RemoteOAuthBrokers:
    """The accounts at each server that declares a provider."""

    __slots__ = ("_choose", "_config", "_lock", "_stores")

    def __init__(
        self, config: Any = None, choose_store: Callable[[], Any] = chosen_store
    ) -> None:
        self._config, self._choose = config, choose_store
        self._stores: tuple[Any, Any] | None = None
        self._lock = threading.Lock()

    def use(self, config: Any) -> None:
        """Take the host's settings; the first ones stay."""
        self._config = self._config or config

    def _kept(self) -> tuple[Any, Any]:
        """The secret store and its accounts."""
        from arbora.fleet.account_store import AccountStore

        with self._lock:
            if self._stores is None:
                store = self._choose()
                self._stores = (store, AccountStore(store))
            return self._stores

    def broker_for(self, cfg: Mapping[str, Any]) -> RemoteOAuthBroker:
        """The accounts at the server of the catalog entry ``cfg``."""
        from arbora.fleet.remote_oauth_broker import RemoteOAuthBroker
        from arbora.fleet.remote_oauth_tokens import ProviderDescriptor

        store, accounts = self._kept()
        return RemoteOAuthBroker(
            str(cfg.get("name", "")),
            ProviderDescriptor(**cfg["oauth_provider"]),
            store,
            partial(_provider_client, dict(cfg), self._config),
            accounts=accounts,
        )

    def grant(
        self, cfg: Mapping[str, Any], url: str, *, refused_revision: str | None = None
    ) -> tuple[dict[str, str], Any] | None:
        """The header of the caller's account at this server, and what names the grant.

        ``None`` when the entry declares no provider. It asks the secret store, and the
        provider when the token has to be renewed, so callers run it in a thread.

        Raises:
            SignInNeeded: the caller has to connect the account (again).
            ProviderUnanswered: the provider does not answer now.
        """
        if not oauth_gated(cfg):
            return None
        return _of_the_caller(self.broker_for(cfg), url, refused_revision)


def _of_the_caller(
    broker: RemoteOAuthBroker, url: str, refused_revision: str | None
) -> tuple[dict[str, str], Any]:
    from arbora.security.actor_context import current_actor

    return broker.grant(current_actor(), url, refused_revision=refused_revision)
