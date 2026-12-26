"""How a person connects their account at a third-party server (ARBORA-IDENTITY-R059).

The registration of the server names its provider. ``begin`` gives the provider's address for
the browser of the person, ``finish`` takes the provider's answer, stores the tokens and ends
the sign-in, ``current`` gives a call the token of its person, renewed when that is needed, and
``take_back`` removes the account here and at the provider. A call of one person never gets the
token of another, and no token goes to an address that is not the registered server.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, replace
from functools import partial
from typing import Any
from urllib.parse import urlencode

import httpx

from arbora.api.domain.fleet.account_contract import Answer, Ended
from arbora.fleet.account_machine import AccountState
from arbora.fleet.account_store import (
    RENEWAL_WITHIN_S,
    Account,
    AccountStore,
    AtTheProvider,
    SignInNeeded,
    account_key,
    account_of_answer,
    granted_scopes,
    owner_of,
)
from arbora.fleet.connect_machine import (
    ConnectEvent,
    ConnectRefused,
    ConnectSignIn,
    Returned,
    way_of,
)
from arbora.fleet.connect_waiting import Waiting, WaitingSignIns, digest
from arbora.fleet.discovery_authority import OAuthGrantBinding
from arbora.fleet.reachable_address import AddressRefused, EgressPolicyError
from arbora.fleet.remote_oauth_tokens import (
    AuthorizationServerMetadata,
    OAuthDiscoveryError,
    OAuthProviderError,
    ProviderDescriptor,
    ProviderRefused,
    ProviderUnanswered,
    discover_authorization_server,
    discover_protected_resource,
    register_client,
    take_back,
    token_request,
)
from arbora.fleet.time_limit import within
from arbora.identity.ports import pkce_challenge

__all__ = ["Begun", "RemoteOAuthBroker"]

logger = logging.getLogger(__name__)
_audit_logger = logging.getLogger("arbora.fleet.remote_oauth_broker.audit")


@dataclass(frozen=True, slots=True)
class Begun:
    """Where the browser goes, and the two values that only it gets."""

    address: str
    state: str
    cookie: str


def _any_time() -> None:
    """No limit for the requests together."""


def _unreadable(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()[:16]


def _audit(event: str, owner: tuple[str, str], server: str, outcome: str) -> None:
    """Who did what, without a name that is readable and without any value of a token."""
    tenant, person = map(_unreadable, owner)
    _audit_logger.info(
        "connected account event=%s server=%s tenant=%s person=%s outcome=%s",
        event,
        server,
        tenant,
        person,
        outcome,
    )


class RemoteOAuthBroker:
    """The accounts of all people at the provider of one server."""

    def __init__(
        self,
        server: str,
        provider: ProviderDescriptor,
        kept: Any,
        client: Callable[[], AbstractContextManager[httpx.Client]],
        *,
        clock: Callable[[], float] = time.time,
        accounts: AccountStore | None = None,
        renewal_within_s: float = RENEWAL_WITHIN_S,
    ) -> None:
        self.server, self.provider = server, provider
        self._kept, self._client, self._clock = kept, client, clock
        self.accounts = accounts or AccountStore(kept, clock=clock)
        self._waiting = WaitingSignIns(kept, lambda: int(clock() * 1000))
        self._renewal_within_s = renewal_within_s
        self._at_the_provider = AtTheProvider(self._renew, self._told_the_provider)

    @contextmanager
    def _asking(self, still: Callable[[], None] = _any_time) -> Iterator[httpx.Client]:
        """The judged client; what it refuses is the refusal of an address (R059.5).

        ``still`` is asked before each request, and raises when it is too late for one.
        """
        try:
            with self._client() as client:
                client.event_hooks = {"request": [lambda _request: still()]}
                yield client
        except EgressPolicyError:
            raise AddressRefused from None

    def _discovered(
        self, client: httpx.Client, issuer: str | None = None
    ) -> AuthorizationServerMetadata:
        resource = discover_protected_resource(client, self.provider.resource_url)
        named = issuer or self.provider.authorization_server_url
        return discover_authorization_server(
            client, resource, authorization_server_url=named
        )

    def key_for(self, tenant: str, person: str) -> str:
        """Where the account of this person at this server is kept."""
        provider = self.provider
        return account_key(tenant, person, provider.provider_id, provider.resource_url)

    # -- The sign-in ---------------------------------------------------------

    def _client_id(
        self, client: httpx.Client, found: AuthorizationServerMetadata, redirect: str
    ) -> str:
        """The declared client, else the one that arbora registered for this way back."""
        if self.provider.client_id:
            return self.provider.client_id
        key = f"connect-client-{digest(chr(10).join((found.issuer, redirect)))}"
        known = self._kept.look(key)
        if known:
            return str(known)
        given = register_client(client, found, redirect)
        if self._kept.compare_and_set(key, None, given):
            return given
        return str(self._kept.look(key) or given)

    def begin(self, actor: Any, way_back: str) -> Begun:
        """The provider's address for the person who pressed "connect" on arbora's page.

        The browser comes back to ``way_back``, below which each provider has its own
        address: so a code tells whose it is, also when the provider does not say it.

        Raises:
            PermissionError: the caller is no verified person.
            OAuthProviderError: the registration does not let people connect.
            OAuthDiscoveryError: the provider can not be used.
            AddressRefused: arbora may not reach the provider.
        """
        tenant, person = owner_of(actor)
        if not self.provider.enabled:
            raise OAuthProviderError("nobody can connect an account at this server")
        with self._asking() as client:
            found = self._discovered(client)
            redirect_uri = f"{way_back}/{way_of(found.issuer)}"
            client_id = self._client_id(client, found, redirect_uri)
        state, cookie = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64)
        scope = " ".join(self.provider.scopes)
        sign_in = ConnectSignIn(
            server=self.server,
            tenant=tenant,
            person=person,
            cookie_sha256=digest(cookie),
            issuer=found.issuer,
            issuer_promised=found.issuer_promised,
            began_ms=int(self._clock() * 1000),
        )
        self._waiting.put(
            Waiting(sign_in, digest(state), verifier, client_id, redirect_uri, scope)
        )
        query = {
            "response_type": "code",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "state": state,
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "S256",
            "resource": self.provider.resource_url,
        }
        query |= {"scope": scope} if scope else {}
        _audit("begin", (tenant, person), self.server, "sent to the provider")
        joint = "&" if "?" in found.authorization_endpoint else "?"
        address = f"{found.authorization_endpoint}{joint}{urlencode(query)}"
        return Begun(address, state, cookie)

    def finish(self, actor: Any, answer: Answer, cookie: str) -> tuple[str, ...]:
        """Take the provider's answer and keep the account; what the provider allows.

        Raises:
            ConnectRefused: the answer connects nothing; the sentence is for the person.
            ProviderRefused: the provider did not take the code.
            ProviderUnanswered: it did not answer.
            SignInNeeded: the person took the account back meanwhile.
        """
        owner = owner_of(actor)
        back = Returned(
            *owner, digest(cookie), answer.issuer, bool(answer.code), answer.way
        )
        try:
            waiting = self._waiting.take(self.server, answer.state, back)
        except ConnectRefused as refused:
            _audit("finish", owner, self.server, refused.code)
            raise
        event = ConnectEvent.NOT_STORED
        try:
            given = self._store(owner, waiting, answer.code)
            event = ConnectEvent.STORED
            return given
        finally:
            done = self._waiting.end(waiting, event)
            _audit("finish", owner, self.server, done.state.value)

    def _store(
        self, owner: tuple[str, str], waiting: Waiting, code: str
    ) -> tuple[str, ...]:
        form = {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": waiting.redirect_uri,
            "client_id": waiting.client_id,
            "code_verifier": waiting.verifier,
            "resource": self.provider.resource_url,
        }
        sign_in = waiting.sign_in
        with self._asking() as client:
            found = self._discovered(client, sign_in.issuer)
            payload = token_request(client, found.token_endpoint, form)
        empty = Account(
            AccountState.CONNECTED,
            self.provider.resource_url,
            granted_scope=waiting.scope,
            issuer=sign_in.issuer,
            client_id=waiting.client_id,
        )
        got = replace(empty, **account_of_answer(empty, payload, self._clock()))
        self._keep(self.key_for(*owner), got, sign_in.began_ms / 1000)
        return granted_scopes(got.granted_scope)

    def _keep(self, key: str, got: Account, began_at: float) -> None:
        """Keep the new account; one that is not kept ends at the provider as well."""
        try:
            if self._allows_more(got):
                raise ProviderRefused("the provider granted more than was asked for")
            self.accounts.connect(key, got, began_at)
        except Exception:
            self._told_the_provider(got)
            raise

    def _allows_more(self, account: Account) -> bool:
        """Whether the token allows more than the registration asks for.

        One that asks for nothing by name leaves it to the provider and the person.
        """
        asked = set(self.provider.scopes)
        return bool(asked) and not set(granted_scopes(account.granted_scope)) <= asked

    # -- The use -------------------------------------------------------------

    def _renew(
        self, account: Account, late: Callable[[Mapping[str, Any]], object]
    ) -> dict[str, Any]:
        """One renewal in its time: discovery, the login server and the token together."""
        work = partial(self._renew_now, account)
        return within(self._renewal_within_s, work, late)

    def _renew_now(self, account: Account, still: Callable[[], None]) -> dict[str, Any]:
        """Only at the issuer and with the client that the token belongs to."""
        form = {
            "grant_type": "refresh_token",
            "refresh_token": account.refresh_token,
            "client_id": account.client_id,
            "resource": self.provider.resource_url,
        }
        try:
            with self._asking(still) as client:
                found = self._discovered(client, account.issuer)
                return token_request(client, found.token_endpoint, form)
        except (OAuthDiscoveryError, AddressRefused) as exc:
            raise ProviderUnanswered("the provider can not be asked now") from exc

    def account(self, key: str, *, refused_revision: str | None = None) -> Account:
        """The account under ``key`` with a token that can be used now.

        Raises:
            SignInNeeded: the person has to connect it (again).
            ProviderUnanswered: it has to be renewed and the provider does not answer.
        """
        if not self.provider.enabled:
            raise OAuthProviderError("nobody can connect an account at this server")
        try:
            found = self.accounts.current(
                key, self._at_the_provider, refused_revision=refused_revision
            )
        except SignInNeeded:
            raise SignInNeeded(self.server) from None
        if self._allows_more(found):
            # The registration asks for less by now, so the person says yes to that first.
            raise SignInNeeded(self.server)
        return found

    def grant(
        self, actor: Any, resource_url: str, *, refused_revision: str | None = None
    ) -> tuple[dict[str, str], OAuthGrantBinding]:
        """The header for this person at exactly the registered server, and what names it.

        Raises:
            OAuthProviderError: the address is another one.
        """
        if resource_url != self.provider.resource_url:
            raise OAuthProviderError("the token belongs to the registered address only")
        tenant, person = owner_of(actor)
        found = self.account(
            self.key_for(tenant, person), refused_revision=refused_revision
        )
        binding = OAuthGrantBinding(
            tenant_id=tenant,
            principal_id=person,
            provider_id=self.provider.provider_id,
            resource_url=resource_url,
            audience=resource_url,
            granted_scopes=granted_scopes(found.granted_scope),
            key_version=found.key_version,
            grant_revision=found.grant_revision,
        )
        return header_of(found), binding

    def standing(self, actor: Any) -> AccountState:
        """Whether this person's account is connected; asks no provider."""
        return self.accounts.read(self.key_for(*owner_of(actor))).state

    def granted(self, actor: Any) -> tuple[str, ...]:
        """What the provider lets arbora do with this person's account."""
        account = self.accounts.read(self.key_for(*owner_of(actor)))
        return granted_scopes(account.granted_scope)

    # -- The end -------------------------------------------------------------

    def take_back(self, actor: Any) -> Ended:
        """Delete the account here, then at the provider; what of that came true."""
        owner = owner_of(actor)
        self._waiting.drop(*owner, self.server)
        taken = self.accounts.remove(self.key_for(*owner), self.provider.resource_url)
        told = self._told_of_all(taken.accounts)
        _audit("take back", owner, self.server, ("here", "here and there")[told])
        return Ended(provider_told=told, removed=taken.removed)

    def _told_of_all(self, accounts: tuple[Account, ...]) -> bool:
        """Tell the provider of each account; whether no token of them is left there.

        A renewal on its way can bring a new token. It is taken back as well, but nobody
        can say so now.
        """
        said = [self._told_the_provider(before) for before in accounts]
        states = {before.state for before in accounts}
        return all(said) and AccountState.RENEWING not in states

    def _told_the_provider(self, before: Account) -> bool:
        # The refresh token first: with it the provider ends the whole grant.
        tokens = list(filter(None, (before.refresh_token, before.access_token)))
        if not tokens:
            return False
        try:
            with self._asking() as client:
                found = self._discovered(client, before.issuer)
                endpoint = found.revocation_endpoint
                if endpoint is None:
                    return False
                said = [
                    take_back(client, endpoint, t, before.client_id) for t in tokens
                ]
        except (OAuthDiscoveryError, AddressRefused):
            logger.warning("the provider was not told of the end", exc_info=True)
            return False
        return all(said)


def header_of(account: Account) -> dict[str, str]:
    """The header that signs a request in with this account."""
    return {"Authorization": f"{account.token_type} {account.access_token}"}
