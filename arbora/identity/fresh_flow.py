"""A fresh sign-in at the provider as the proof for one decision (ARBORA-IDENTITY-R049).

Arbora's own page asks the person to sign in once more, for one approval.
The sign-in opens no session and changes no right. It ends in a proof that counts for
exactly the thing the page showed, in the browser that asked, and only once.

What the person confirms is in the digest of a ``FreshBinding``. That digest travels in the
nonce, so the provider signs it. The engine keeps the state of the sign-in and the proof,
sealed and for one use, so any instance can go on where another one began.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Protocol
from urllib.parse import urlencode, urlsplit

from .engine import IdentityUnavailable
from .federated import (
    FRESH_PROOF,
    FRESH_STATE,
    FederatedRefused,
    state_key,
    token_op,
)
from .oidc import OidcTokenRefused, check_id_token_claims
from .oidc_transport import pkce_challenge
from .ports import FRESH_CALLBACK

if TYPE_CHECKING:
    from .fresh_sign_in import FreshBinding, FreshSignIn, RequiredMethods
    from .oidc_transport import HttpOidcTransport

__all__ = [
    "FRESH_CALLBACK",
    "FRESH_COOKIE",
    "EngineSeals",
    "FreshClient",
    "FreshFlow",
    "FreshFlowRefused",
    "Seals",
    "cookie_digest",
    "fresh_client",
    "page_origin",
]

#: ``Lax``, not ``Strict``: the provider sends the browser back from another site.
FRESH_COOKIE = "__Host-arbora_fresh"
#: From the click to the answer of the provider, and from there to the decision.
SIGN_IN_TTL_MS = 600_000
PROOF_TTL_MS = 300_000
#: The start is the click, not the moment at which the page was shown.
START_TOLERANCE_MS = 5_000

SENTENCES = MappingProxyType(
    {
        "FRESH_SIGN_IN_SPENT": "This confirmation was used, has expired or began in another browser. "
        "Start again from the request.",
        "FRESH_SIGN_IN_CANCELLED": "The provider ended the sign-in. Nothing was confirmed.",
        "FRESH_SIGN_IN_OTHER_PROVIDER": "Your account is not one of the provider that signs people in here. "
        "Nothing was confirmed.",
        "FRESH_SIGN_IN_REFUSED": "The provider's answer was not accepted. Nothing was confirmed.",
    }
)


class FreshFlowRefused(PermissionError):
    """The sign-in proves nothing; the sentence is for the person."""

    def __init__(self, code: str, sentence: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.sentence = sentence or SENTENCES[code]


def cookie_digest(cookie: str) -> str:
    """What a binding knows of the browser: the hash of its cookie, never the cookie."""
    return hashlib.sha256(cookie.encode()).hexdigest()


class Seals(Protocol):
    """Where a sign-in and its proof wait, sealed, each for one use."""

    async def put(self, name: str, nonce: str, content: str, ttl_ms: int) -> None:
        """Keep one entry."""
        ...

    async def take(self, name: str) -> tuple[str, str] | None:
        """``(nonce, content)`` and the entry is gone; ``None`` when there is none."""
        ...


class EngineSeals:
    """The engine's login states, under the identity broker's right."""

    def __init__(
        self,
        connect: Callable[[], Awaitable[Any]],
        graph: str,
        broker: Callable[[], Awaitable[Mapping[str, Any]]],
    ) -> None:
        self._connect, self._graph, self._broker = connect, graph, broker

    async def _op(self, op: str, request: dict[str, Any], kind: str) -> Any:
        from arbora.security.anonymous import client_scope

        claims = await self._broker()
        client = await self._connect()
        with client_scope(client, dict(claims)):
            return await token_op(client, self._graph, op, request, kind)

    async def put(self, name: str, nonce: str, content: str, ttl_ms: int) -> None:
        request = {
            "state": name,
            "nonce": nonce,
            "pkce_verifier": content,
            "ttl_ms": ttl_ms,
        }
        await self._op("register_login_state", request, "done")

    async def take(self, name: str) -> tuple[str, str] | None:
        try:
            held = await self._op("consume_login_state", {"state": name}, "login_state")
        except FederatedRefused:
            return None
        return str(held["nonce"]), str(held["pkce_verifier"])


@dataclass(frozen=True, slots=True)
class FreshClient:
    """The provider and the client that people sign in with."""

    idp_id: str
    issuer: str
    client_id: str
    origin: str
    secret: Callable[[], str]

    @property
    def redirect_uri(self) -> str:
        return self.origin.rstrip("/") + FRESH_CALLBACK


def page_origin(config: Any) -> str:
    """The address of the page on which a person confirms; empty when there is none.

    That is the web interface, or arbora's own public address where no web interface runs.
    """
    from arbora.core.environment import read_env

    public = str(read_env("MCP_PUBLIC_BASE_URL", "") or "")
    for address in (str(config.webui_origin or ""), public):
        parts = urlsplit(address.strip())
        if parts.scheme in ("http", "https") and parts.netloc:
            return f"{parts.scheme}://{parts.netloc}"
    return ""


def fresh_client(config: Any) -> FreshClient:
    """The client for people, as the browser sign-in uses it.

    Raises:
        SignInMisconfigured: a setting is missing; the sentence names it.
    """
    from arbora.core.environment import read_env

    from .deployment_settings import provider_of
    from .sign_in_checks import SignInMisconfigured
    from .web_client import people_issuer, web_client

    origin, client = page_origin(config), web_client()
    if not origin:
        raise SignInMisconfigured(
            "Nobody can confirm with a fresh sign-in: set WEBUI_ORIGIN, or "
            "MCP_PUBLIC_BASE_URL where no web interface runs, to the address people open."
        )
    if not client:
        raise SignInMisconfigured(
            "Nobody can confirm with a fresh sign-in: WEBUI_OIDC_CLIENT_ID is missing, "
            "the client for people."
        )
    idp_id, issuer = provider_of(config)
    return FreshClient(
        idp_id,
        people_issuer(issuer),
        client,
        origin,
        lambda: str(read_env("WEBUI_OIDC_CLIENT_SECRET") or ""),
    )


#: The binding of ``(purpose, reference, cookie digest, start time)`` as arbora's own record
#: states it now. A changed request has another digest, and the old sign-in ends there.
BindingOf = Callable[[str, str, str, int], Awaitable["FreshBinding"]]


class FreshFlow:
    """Start, callback and the one use of the proof."""

    def __init__(
        self,
        seals: Seals,
        transport: HttpOidcTransport,
        client: FreshClient,
        *,
        required: RequiredMethods | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._seals, self._transport, self._client = seals, transport, client
        self._required, self._clock = required, clock

    def now_ms(self) -> int:
        return int(self._clock() * 1000)

    async def start(self, binding: FreshBinding, cookie: str) -> str:
        """The provider's address for the person who pressed "sign in and confirm".

        Only the ``POST`` of arbora's own page calls this, after it showed what is
        confirmed and set ``cookie``.
        """
        if binding.cookie_sha256 != cookie_digest(cookie):
            raise ValueError("the binding is for another browser")
        if abs(self.now_ms() - binding.started_at_ms) > START_TOLERANCE_MS:
            raise ValueError("the binding starts when the person asks to sign in")
        self._require_provider(binding)
        client = self._client
        endpoint = await self._transport.authorization_endpoint(client.issuer)
        name = secrets.token_urlsafe(24)
        state = f"{client.idp_id}{FRESH_STATE}{name}"
        nonce = f"{secrets.token_urlsafe(24)}.{binding.digest()}"
        verifier = secrets.token_urlsafe(48)
        content = {
            "verifier": verifier,
            "purpose": binding.purpose,
            "reference": binding.reference,
            "started_at_ms": binding.started_at_ms,
        }
        await self._seals.put(
            state_key(state, cookie), nonce, json.dumps(content), SIGN_IN_TTL_MS
        )
        query = {
            "response_type": "code",
            "client_id": client.client_id,
            "redirect_uri": client.redirect_uri,
            "scope": "openid",
            "state": state,
            "nonce": nonce,
            "code_challenge": pkce_challenge(verifier),
            "code_challenge_method": "S256",
            "prompt": "login",
            "max_age": "0",
        }
        if self._required is not None and self._required.acr:
            query["acr_values"] = " ".join(self._required.acr)
        return f"{endpoint}{'&' if '?' in endpoint else '?'}{urlencode(query)}"

    async def complete(
        self, query: Mapping[str, str], cookie: str, binding_of: BindingOf
    ) -> tuple[FreshBinding, str]:
        """The provider's answer: what was confirmed, and the name of the sealed proof.

        Raises:
            FreshFlowRefused: the answer proves nothing.
            FreshSignInRefused: the person did not sign in for exactly this request.
            IdentityUnavailable: the provider or the engine did not answer.
        """
        state = query.get("state", "")
        ours = state.startswith(self._client.idp_id + FRESH_STATE)
        held = (
            await self._seals.take(state_key(state, cookie))
            if ours and cookie
            else None
        )
        if held is None:
            raise FreshFlowRefused("FRESH_SIGN_IN_SPENT")
        if "error" in query or not query.get("code"):
            raise FreshFlowRefused("FRESH_SIGN_IN_CANCELLED")
        nonce, content = held[0], json.loads(held[1])
        claims = await self._claims(query["code"], str(content["verifier"]), nonce)
        binding = await binding_of(
            str(content["purpose"]),
            str(content["reference"]),
            cookie_digest(cookie),
            int(content["started_at_ms"]),
        )
        self._require_provider(binding)
        fresh = self._fresh(claims, binding, nonce)
        proof = f"{FRESH_PROOF}{secrets.token_urlsafe(24)}"
        await self._seals.put(
            state_key(proof, cookie),
            binding.digest(),
            json.dumps(asdict(fresh)),
            PROOF_TTL_MS,
        )
        return binding, proof

    def _require_provider(self, binding: FreshBinding) -> None:
        """The tokens are checked against one provider, so the person must be its account."""
        if binding.provider != self._client.idp_id:
            raise FreshFlowRefused("FRESH_SIGN_IN_OTHER_PROVIDER")

    async def _claims(self, code: str, verifier: str, nonce: str) -> Mapping[str, Any]:
        """The claims of an ID token that the provider signed for this one request."""
        client = self._client
        try:
            answer = await self._transport.exchange(
                client.issuer,
                client_id=client.client_id,
                client_secret=client.secret(),
                code=code,
                verifier=verifier,
                redirect_uri=client.redirect_uri,
            )
            check_id_token_claims(
                answer.claims,
                issuer=client.issuer,
                audience=client.client_id,
                nonce=nonce,
                now=datetime.fromtimestamp(self._clock(), UTC),
            )
        except (PermissionError, OidcTokenRefused):
            raise FreshFlowRefused("FRESH_SIGN_IN_REFUSED") from None
        return answer.claims

    def _fresh(
        self, claims: Mapping[str, Any], binding: FreshBinding, nonce: str
    ) -> FreshSignIn:
        from .fresh_sign_in import fresh_from_claims

        return fresh_from_claims(
            claims,
            binding,
            nonce=nonce,
            now_ms=self.now_ms(),
            required=self._required,
        )

    async def spend(
        self, proof: str, cookie: str, binding: FreshBinding
    ) -> FreshSignIn:
        """Use the proof up for ``binding``, right before the decision.

        The sign-in is judged again now: its age counts here, not at the callback.

        Raises:
            FreshFlowRefused: it was used, has expired or belongs to another browser.
            FreshSignInRefused: it is too old by now, or the request is no longer what
                the person saw.
        """
        from .fresh_sign_in import FreshSignIn, check_fresh

        named = proof.startswith(FRESH_PROOF)
        held = await self._seals.take(state_key(proof, cookie)) if named else None
        if held is None:
            raise FreshFlowRefused("FRESH_SIGN_IN_SPENT")
        found = json.loads(held[1])
        if not isinstance(found, dict):
            raise IdentityUnavailable("the sealed proof is outside its contract")
        fresh = FreshSignIn.unsealed(found)
        check_fresh(fresh, binding, now_ms=self.now_ms())
        return fresh
