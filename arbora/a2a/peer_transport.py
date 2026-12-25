"""The hub-federation transport to a registered peer (ARBORA-A2A-R024).

A peer is called through the one A2A client of the SDK (``scion_sdk.a2a.A2AClient``):
each message of the group is one ``message/send`` to the peer's endpoint, and the
peer's text reply is one reply. The peer's credential is only a reference in the
registry (``ARBORA-A2A-R001.7``); it is resolved here, per forward, and rides as a
bearer header on the client's HTTP transport. Nothing else holds it.

A run on the peer can have effects, so a message that the peer may have received is
never sent again. Only a send that certainly did not reach the peer is repeated, with
the same message id. A forward is all or nothing: one message without an answer refuses
the whole group, so nothing is appended to the topic for a half-answered group. The
refusal is ``INDETERMINATE`` as soon as the peer may have run a message of the group.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from typing import Any

import httpx

from arbora.api.domain.a2a.hub_federation import FederationRefused
from arbora.core.transport import checked_async_transport
from arbora.security.named_secrets import OPERATOR, Namer, of_tenant, read_named

logger = logging.getLogger(__name__)


__all__ = [
    "A2APeerTransport",
    "PEER_CREDENTIAL_UNAVAILABLE",
    "PEER_UNREACHABLE",
    "runtime_credential",
]

PEER_CREDENTIAL_UNAVAILABLE = "PEER_CREDENTIAL_UNAVAILABLE"
PEER_UNREACHABLE = "PEER_UNREACHABLE"
MESSAGE_NOT_TEXT = "MESSAGE_NOT_TEXT"
DEFAULT_ATTEMPTS = 3
_BACKOFF_S = 1.0

#: Resolve one credential reference to its bearer value; raises when unavailable.
ResolveCredential = Callable[[str, Namer], str]


def runtime_credential(reference: str, by: Namer) -> str:
    """The value of a registry reference (``openbao:kv/x#field``) that ``by`` may name."""
    from scion_sdk.credentials.runtime_references import (
        resolve_runtime_secret_reference,
    )

    scheme, _sep, target = reference.partition(":")
    scheme = "vault" if scheme == "openbao" else scheme
    full = f"{scheme}://{target.removeprefix('//')}"
    return read_named(full, by, resolve_runtime_secret_reference)


def _author(peer: Mapping[str, Any]) -> Namer:
    """Who named the credential of ``peer``.

    Each registration through the operation leaves a revision, so a record without one was
    written by the operator into the file.
    """
    registered = bool(peer.get("revisions"))
    return of_tenant(str(peer.get("tenant") or "")) if registered else OPERATOR


class _Bearer(httpx.AsyncBaseTransport):
    """Add the peer's bearer credential to every request of one client."""

    def __init__(self, token: str, inner: httpx.AsyncBaseTransport) -> None:
        self._token = token
        self._inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        request.headers["Authorization"] = f"Bearer {self._token}"
        return await self._inner.handle_async_request(request)

    async def aclose(self) -> None:
        await self._inner.aclose()


class A2APeerTransport:
    """Forward a message group to one peer hub over the SDK A2A client."""

    def __init__(
        self,
        *,
        resolve_credential: ResolveCredential = runtime_credential,
        inner: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep,
        attempts: int = DEFAULT_ATTEMPTS,
        timeout_s: float = 60.0,
        private_hosts: Collection[str] = (),
    ) -> None:
        if not 1 <= attempts <= 10:
            raise ValueError("attempts must be within [1, 10]")
        self._resolve = resolve_credential
        self._inner = inner
        self._sleep = sleep
        self._attempts = attempts
        self._timeout = timeout_s
        #: The private hosts that the operator named; no other one is a peer.
        self._private_hosts = private_hosts

    async def forward(
        self,
        peer: Mapping[str, Any],
        messages: Sequence[bytes],
        message_ids: Sequence[str],
    ) -> list[bytes]:
        try:
            texts = [bytes(m).decode("utf-8") for m in messages]
        except UnicodeDecodeError:
            raise FederationRefused(MESSAGE_NOT_TEXT) from None
        client = self._client(peer)
        replies: list[bytes] = []
        for text, message_id in zip(texts, message_ids, strict=True):
            result = await self._send(client, str(peer["endpoint"]), text, message_id)
            replies.append(_reply(result, message_id, len(replies)))
        return replies

    def _client(self, peer: Mapping[str, Any]) -> Any:
        """The SDK client that carries this peer's credential."""
        from scion_sdk.a2a import A2AClient

        try:
            token = self._resolve(str(peer["credential_ref"]), _author(peer))
        except (LookupError, OSError, RuntimeError, ValueError) as exc:
            # The log never names the reference or the value.
            logger.warning("the credential is unavailable: %s", type(exc).__name__)
            raise FederationRefused(PEER_CREDENTIAL_UNAVAILABLE) from None
        return A2AClient(
            timeout=self._timeout,
            transport=_Bearer(
                token, self._inner or checked_async_transport(self._private_hosts)
            ),
        )

    async def _send(
        self, client: Any, endpoint: str, text: str, message_id: str
    ) -> Any:
        """Send one message; repeat only a send that never reached the peer."""
        attempt = 1
        while True:
            result = await client.send(endpoint, text, message_id=message_id)
            if result.failure != "not_sent" or attempt >= self._attempts:
                return result
            await self._sleep(_BACKOFF_S * attempt)
            attempt += 1


def _reply(result: Any, message_id: str, answered: int) -> bytes:
    if not (result.ok and result.content):
        raise _refusal(result.failure, message_id, answered)
    return str(result.content).encode("utf-8")


def _refusal(failure: str | None, message_id: str, answered: int) -> FederationRefused:
    """An ordinary failure only when no message of the group can have run.

    A peer can also answer with an error after it started the run, so its refusal does
    not prove that nothing happened.
    """
    logger.warning("the peer gave no answer (%s) to message %s", failure, message_id)
    if failure == "not_sent" and not answered:
        return FederationRefused(PEER_UNREACHABLE)
    return FederationRefused(
        "INDETERMINATE", {"message_id": message_id, "answered": answered}
    )
