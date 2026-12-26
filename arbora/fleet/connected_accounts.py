"""What a person does with their own accounts at the servers of this fleet (ARBORA-IDENTITY-R059.2).

Every call blocks on the secret store or on the provider, so the page runs it in a thread.
The catalog names the provider of a server; nothing of the request does.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from arbora.api.domain.fleet.account_contract import AccountRefused, Answer, Ended
from arbora.fleet.account_machine import AccountState
from arbora.fleet.account_store import SignInNeeded
from arbora.fleet.connect_machine import ConnectRefused
from arbora.fleet.oauth_brokers import RemoteOAuthBrokers, oauth_gated
from arbora.fleet.reachable_address import ALLOW_HOST, AddressRefused
from arbora.fleet.remote_oauth_broker import Begun, RemoteOAuthBroker
from arbora.fleet.remote_oauth_tokens import (
    OAuthDiscoveryError,
    OAuthProviderError,
    ProviderRefused,
    ProviderUnanswered,
    ResourceRefused,
)
from arbora.security.secrets import SecretStoreUnanswered

__all__ = ["ConnectedAccounts", "NotConnectable"]

_NOT_NOW = (
    "The provider or the secret store does not answer. Nothing was changed. Try again; a "
    "sign-in that was under way starts again from arbora."
)
_UNKNOWN = "No server of this name takes an account."
_NOT_TAKEN = "The provider did not accept the sign-in. Nothing was connected."
_NOT_USABLE = (
    "The provider of this server can not be used. Its registration has to change."
)
_ENDED = (
    "You ended the connection during this sign-in. Nothing was connected. Start again."
)
_ELSEWHERE = (
    "The server says that a sign-in there is for another address than its own, so arbora "
    "does not use it. Tell whoever runs the server."
)
type Catalog = Callable[[], Mapping[str, Mapping[str, Any]]]


class NotConnectable(LookupError):
    """No server of this name takes an account; it says nothing about other servers."""


#: The answer for each refusal. No text of a provider gets into it.
_ANSWERS: tuple[tuple[type[Exception], tuple[int, str, str]], ...] = (
    (NotConnectable, (404, "NOT_FOUND", _UNKNOWN)),
    (ProviderUnanswered, (503, "PROVIDER_UNAVAILABLE", _NOT_NOW)),
    (ProviderRefused, (403, "INTERACTION_REQUIRED", _NOT_TAKEN)),
    (AddressRefused, (403, "ADDRESS_NOT_ALLOWED", f"Not connected: {ALLOW_HOST}")),
    (SignInNeeded, (409, "INTERACTION_REQUIRED", _ENDED)),
    (ResourceRefused, (409, "PROVIDER_NOT_USABLE", _ELSEWHERE)),
    (OAuthDiscoveryError, (409, "PROVIDER_NOT_USABLE", _NOT_USABLE)),
    (OAuthProviderError, (409, "PROVIDER_NOT_USABLE", _NOT_USABLE)),
)


def _answer_to(why: Exception) -> tuple[int, str, str] | None:
    if isinstance(why, ConnectRefused):
        return 403, why.code, why.sentence
    if isinstance(why, SecretStoreUnanswered):
        return 503, "UNAVAILABLE", str(why) or _NOT_NOW
    found = (answer for kind, answer in _ANSWERS if isinstance(why, kind))
    return next(found, None)


@contextmanager
def _said_to_the_person() -> Iterator[None]:
    """Each known refusal as a sentence for the page; an unknown fault stays a fault."""
    try:
        yield
    except (LookupError, RuntimeError, PermissionError) as why:
        answer = _answer_to(why)
        if answer is None:
            raise
        raise AccountRefused(*answer) from None


class ConnectedAccounts:
    """Bound once to the served catalog; before that no server is known."""

    __slots__ = ("_brokers", "_catalog")

    def __init__(self, brokers: RemoteOAuthBrokers) -> None:
        self._brokers = brokers
        self._catalog: Catalog = dict

    def bind(self, catalog: Catalog) -> None:
        self._catalog = catalog

    def _at(self, server: str) -> RemoteOAuthBroker:
        cfg = self._catalog().get(server) or {}
        if not oauth_gated(cfg):
            raise NotConnectable("no server of this name takes an account")
        return self._brokers.broker_for({**cfg, "name": server})

    @_said_to_the_person()
    def begin(self, actor: Any, server: str, way_back: str) -> Begun:
        return self._at(server).begin(actor, way_back)

    @_said_to_the_person()
    def finish(
        self, actor: Any, server: str, answer: Answer, cookie: str
    ) -> tuple[str, ...]:
        return self._at(server).finish(actor, answer, cookie)

    @_said_to_the_person()
    def standing(self, actor: Any, server: str) -> AccountState:
        return self._at(server).standing(actor)

    @_said_to_the_person()
    def granted(self, actor: Any, server: str) -> tuple[str, ...]:
        return self._at(server).granted(actor)

    @_said_to_the_person()
    def take_back(self, actor: Any, server: str) -> Ended:
        return self._at(server).take_back(actor)
