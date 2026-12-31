"""The connected account on the wire: one header, renewed once when the server says no (R059.7).

The server's 401 says that it did not act, so the same request may go again with a new token.
A lost answer says nothing of the kind and is never repeated here. What the person has to do
is noted on the running call, because the client library turns every failure into its own.
"""

from __future__ import annotations

import json
import logging
from collections.abc import (
    AsyncGenerator,
    Awaitable,
    Callable,
    Generator,
    Iterable,
    Mapping,
)
from dataclasses import dataclass
from typing import Any

import httpx

from arbora.access.credential_use import CredentialRefusal, CredentialRefused
from arbora.fleet.account_store import SignInNeeded
from arbora.fleet.child_outcome import ChildCall

__all__ = ["AccountAuth", "SignedIn", "missing_sign_in", "sign_in_refusal"]

logger = logging.getLogger(__name__)

_CALLS_THE_TOOL = "tools/call"
_NOT_NOW = (
    "the account at {} can not be used now, because its provider or the secret store "
    "does not answer; nothing was done, try again"
)
_NEEDED = (
    "sign-in to {} needed; nothing was done. The person connects the account on "
    "arbora's page: {}"
)
_OF_THE_OWNER = (
    "sign-in to {} needed; nothing was done. The owner of the account that this server "
    "uses has to connect it"
)
#: How the store, the provider and the grant say that there is no token.
_NO_ACCOUNT = (PermissionError, RuntimeError, CredentialRefused)


@dataclass(frozen=True, slots=True)
class SignedIn:
    """What signs a request in, and the name of its token."""

    headers: Mapping[str, str]
    revision: str

    def __repr__(self) -> str:
        return "SignedIn(...)"


#: Gives a newer token than the one of the named revision, or raises why there is none.
Renew = Callable[[str], Awaitable[SignedIn]]


def _method_of(request: Any) -> str:
    """The JSON-RPC method of a request, or empty for a stream or a goodbye."""
    try:
        sent = json.loads(request.content)
    except (ValueError, RuntimeError, httpx.StreamError):
        return ""
    return str(sent.get("method", "")) if isinstance(sent, Mapping) else ""


class AccountAuth(httpx.Auth):
    """Signs each request in with the account of one person, for one call."""

    requires_request_body = True

    def __init__(
        self, server: str, first: SignedIn, renew: Renew, call: ChildCall
    ) -> None:
        self._server, self._now, self._renew = server, first, renew
        self._call = call

    async def async_auth_flow(self, request: Any) -> AsyncGenerator[Any, Any]:
        request.headers.update(self._now.headers)
        response = yield request
        if response.status_code != httpx.codes.UNAUTHORIZED:
            return
        refused = self._now.revision
        try:
            self._now = await self._renew(refused)
        except _NO_ACCOUNT as why:
            logger.info("%s took no account of the caller", self._server)
            self._note(request, why)
            return
        request.headers.update(self._now.headers)
        response = yield request
        if response.status_code == httpx.codes.UNAUTHORIZED:
            self._note(request, SignInNeeded(self._server))

    def _note(self, request: Any, why: Exception) -> None:
        self._call.refuse_sign_in(why, on_call=_method_of(request) == _CALLS_THE_TOOL)

    def auth_flow(self, request: Any) -> Generator[Any, Any]:
        # The flow drives only asynchronously, so the sync path refuses: the
        # raise lands on the first drive of httpx's sync_auth_flow, exactly
        # where a refusing generator would raise, without a dead yield.
        raise RuntimeError("the connection to a connector is asynchronous")


def _way(server: str) -> str:
    """The command that opens the page, else its address, else how to get one."""
    from arbora.security.anonymous import how_to_connect

    ways = how_to_connect(server)
    named = (ways.get(way) for way in ("open_command", "connect_url", "start_command"))
    return next(filter(None, named), "")


def _is_of(why: BaseException, refusal: CredentialRefusal) -> bool:
    return isinstance(why, CredentialRefused) and why.refusal is refusal


def missing_sign_in(
    server: str, leaves: Iterable[BaseException], call: ChildCall | None
) -> tuple[str, str] | None:
    """What :func:`sign_in_refusal` says of a failed exchange, if it was a sign-in."""
    noted = getattr(call, "sign_in", None)
    found = (sign_in_refusal(server, why) for why in (noted, *leaves) if why)
    return next(filter(None, found), None)


def sign_in_refusal(server: str, why: BaseException) -> tuple[str, str] | None:
    """The code and the sentence for ``why``; ``None`` when it is about something else."""
    from arbora.fleet.remote_oauth_tokens import OAuthProviderError, ProviderUnanswered
    from arbora.security.secrets import SecretStoreUnanswered

    if isinstance(why, SignInNeeded):
        return "INTERACTION_REQUIRED", _NEEDED.format(server, _way(server))
    if _is_of(why, CredentialRefusal.INTERACTION_REQUIRED):
        return "INTERACTION_REQUIRED", _OF_THE_OWNER.format(server)
    if isinstance(why, ProviderUnanswered | SecretStoreUnanswered) or _is_of(
        why, CredentialRefusal.PROVIDER_UNAVAILABLE
    ):
        return "PROVIDER_UNAVAILABLE", _NOT_NOW.format(server)
    if isinstance(why, CredentialRefused):
        return "PERMISSION_DENIED", f"credential access denied: {why.refusal.value}"
    if isinstance(why, OAuthProviderError):
        return "PERMISSION_DENIED", f"nothing was done: {why}"
    return None
