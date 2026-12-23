"""The HTTP side of the OIDC code flow: discovery, code exchange, ID-token signature.

Only the network and the signature live here. Issuer, audience, expiry and nonce are
checked by ``arbora.identity.oidc.check_id_token_claims`` over the claims this returns,
so the one check owner stays one (ARBORA-IDENTITY-R009.2.2, R009.2.3).

Providers put the tenant, roles and groups of a person into different places. They are read
from the ID token, then from the access token when it is a signed token of the same provider,
then from the userinfo endpoint. An earlier place wins, and a later one only adds claims that
the earlier ones lack (ARBORA-IDENTITY-R009.3).
"""

from __future__ import annotations

import base64
import hashlib
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from .engine import IdentityUnavailable

logger = logging.getLogger(__name__)
_ALGORITHMS = ("RS256", "RS384", "RS512", "ES256", "ES384", "PS256", "EdDSA")
_TIMEOUT_SECONDS = 5.0
#: Claims about the sign-in itself; only the ID token states them.
_PROTOCOL_CLAIMS = frozenset(
    {
        "iss", "sub", "aud", "exp", "iat", "nbf", "nonce", "azp", "auth_time",
        "acr", "amr", "at_hash", "c_hash", "sid", "jti", "typ", "scope",
    }
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class Exchanged:
    """A signature-verified ID token: its raw form (the logout hint) and its claims."""

    id_token: str
    claims: Mapping[str, Any]


class HttpOidcTransport:
    """Discovery, token endpoint and JWKS over one injected ``httpx`` client factory."""

    def __init__(self, client_factory: Callable[[], Any] | None = None) -> None:
        self._factory = client_factory or _default_client

    @asynccontextmanager
    async def _open(self) -> AsyncIterator[Any]:
        """One client; a provider that does not answer is "unavailable", never a crash."""
        import httpx

        try:
            async with self._factory() as http:
                yield http
        except httpx.HTTPError as error:
            logger.warning(
                "the OIDC provider does not answer (%s); people can not sign in with it",
                type(error).__name__,
            )
            raise IdentityUnavailable("OIDC provider does not answer") from None

    async def _discovery(self, issuer: str) -> dict[str, Any]:
        url = issuer.rstrip("/") + "/.well-known/openid-configuration"
        async with self._open() as http:
            reply = await http.get(url)
        document = _json(reply)
        if document.get("issuer") != issuer:
            raise IdentityUnavailable("OIDC discovery issuer disagrees")
        return document

    async def authorization_endpoint(self, issuer: str) -> str:
        return _endpoint(await self._discovery(issuer), "authorization_endpoint")

    async def refuses_client(
        self, issuer: str, client_id: str, redirect_uri: str
    ) -> bool:
        """Whether the provider plainly refuses a sign-in with this client and address.

        Many providers answer 400 then; one that shows its own error page with 200 is not
        recognised, so ``False`` is no proof that the client is right.
        """
        endpoint = await self.authorization_endpoint(issuer)
        async with self._open() as http:
            reply = await http.get(
                endpoint,
                params={
                    "response_type": "code",
                    "client_id": client_id,
                    "redirect_uri": redirect_uri,
                    "scope": "openid",
                    "state": "arbora-setup-check",
                    "nonce": "arbora-setup-check",
                    "code_challenge": "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM",
                    "code_challenge_method": "S256",
                },
            )
        return bool(400 <= reply.status_code < 500)

    async def end_session_endpoint(self, issuer: str) -> str | None:
        document = await self._discovery(issuer)
        value = document.get("end_session_endpoint")
        return value if _protected(document, value) else None

    async def exchange(
        self,
        issuer: str,
        *,
        client_id: str,
        client_secret: str,
        code: str,
        verifier: str,
        redirect_uri: str,
    ) -> Exchanged:
        """Swap the code (with the PKCE verifier) for a signature-verified ID token."""
        document = await self._discovery(issuer)
        async with self._open() as http:
            reply = await http.post(
                _endpoint(document, "token_endpoint"),
                data={
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": redirect_uri,
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code_verifier": verifier,
                },
            )
            if 400 <= reply.status_code < 500:
                raise PermissionError("the provider refused the code")
            answer = _json(reply)
            token = answer.get("id_token")
            if not isinstance(token, str) or not token:
                raise PermissionError("the provider returned no ID token")
            jwks = _json(await http.get(_endpoint(document, "jwks_uri")))
            claims = _verified_claims(token, jwks)
            access = _text(answer.get("access_token"))
            stated = _access_claims(access, jwks, claims, client_id)
            claims = await _completed(http, document, access, _with(claims, stated))
        return Exchanged(token, claims)


def _with(first: Mapping[str, Any], more: Mapping[str, Any]) -> dict[str, Any]:
    """``first`` and the facts of ``more`` that it lacks."""
    added = {k: v for k, v in more.items() if k not in _PROTOCOL_CLAIMS}
    return {**added, **first}


def _states_enough(claims: Mapping[str, Any]) -> bool:
    """Whether the tenant and any role or group are known already."""
    from arbora.security.provider_claims import provider_groups, provider_roles
    from arbora.security.tenant_rules import TenantRefused, tenant_for

    try:
        tenant = tenant_for(claims)
    except TenantRefused:
        return False
    return bool(tenant and (provider_roles(claims) or provider_groups(claims)))


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _access_claims(
    token: str, jwks: Mapping[str, Any], identity: Mapping[str, Any], client: str
) -> Mapping[str, Any]:
    """The facts of a signed access token; an opaque one has none.

    It counts only for the same issuer and person, and only when it was issued to this
    client. Its audience is the services it is for, so it does not name this client.
    """
    if token.count(".") != 2:
        return {}
    try:
        claims = _verified_claims(token, jwks)
    except PermissionError:
        logger.debug(
            "the access token is not signed with the provider's published keys"
        )
        return {}
    same = all(claims.get(name) == identity.get(name) for name in ("iss", "sub"))
    issued_to = {claims.get(name) for name in ("azp", "client_id", "cid", "appid")}
    return claims if same and issued_to <= {None, client} else {}


async def _completed(
    http: Any, document: Mapping[str, Any], access: str, claims: Mapping[str, Any]
) -> Mapping[str, Any]:
    """``claims`` and, when they name no tenant or role, the answer of ``userinfo``."""
    if not access or _states_enough(claims):
        return claims
    return _with(claims, await _userinfo(http, document, access, claims))


async def _userinfo(
    http: Any, document: Mapping[str, Any], access: str, identity: Mapping[str, Any]
) -> Mapping[str, Any]:
    """The facts of the userinfo endpoint, or none when the provider has no such endpoint.

    An endpoint that does not answer stops the sign-in: a missing fact takes a role away,
    and an outage must not.
    """
    url = document.get("userinfo_endpoint")
    if not isinstance(url, str) or not _protected(document, url):
        return {}
    reply = await http.get(url, headers={"Authorization": f"Bearer {access}"})
    claims = _json(reply)
    if claims.get("sub") != identity.get("sub"):
        raise PermissionError("the userinfo answer is about another person")
    return claims


def _default_client() -> Any:
    import httpx

    return httpx.AsyncClient(timeout=_TIMEOUT_SECONDS, follow_redirects=False)


def _protected(document: Mapping[str, Any], url: object) -> bool:
    """Whether an address of the provider may carry a code or a token.

    Only ``https``. A provider on this machine, for a first try, may use plain ``http``
    when its issuer and the address both state a loopback address. A name does not count,
    ``localhost`` included: what it leads to is somebody else's word.
    """
    if not isinstance(url, str):
        return False
    return url.startswith("https://") or (
        _here(str(document.get("issuer") or "")) and _here(url)
    )


def _here(url: str) -> bool:
    """Whether ``url`` is plain ``http`` to a literal loopback address."""
    from arbora.security.anonymous import loopback

    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme == "http" and loopback(parts.hostname or "")


def _endpoint(document: Mapping[str, Any], name: str) -> str:
    value = document.get(name)
    if not isinstance(value, str) or not _protected(document, value):
        raise IdentityUnavailable(f"OIDC discovery lacks an https {name}")
    return value


def _json(reply: Any) -> dict[str, Any]:
    if reply.status_code != 200:
        raise IdentityUnavailable("OIDC provider answered unavailable")
    try:
        body = reply.json()
    except ValueError:
        raise IdentityUnavailable("OIDC provider answered no JSON") from None
    if not isinstance(body, dict):
        raise IdentityUnavailable("OIDC provider answered an unexpected shape")
    return body


def _verified_claims(token: str, jwks: Mapping[str, Any]) -> Mapping[str, Any]:
    import jwt

    try:
        header = jwt.get_unverified_header(token)
        keys = [k for k in jwks.get("keys", []) if k.get("kid") == header.get("kid")]
        if len(keys) != 1 or header.get("alg") not in _ALGORITHMS:
            raise PermissionError("ID token key is unknown")
        return jwt.decode(
            token,
            jwt.PyJWK.from_dict(keys[0]).key,
            algorithms=[header["alg"]],
            options={
                "verify_aud": False,
                "verify_iss": False,
                "verify_exp": False,
                "verify_nbf": False,
                "verify_iat": False,
            },
        )
    except jwt.PyJWTError:
        raise PermissionError("ID token signature is invalid") from None


def pkce_challenge(verifier: str) -> str:
    """The ``S256`` challenge of a PKCE verifier."""
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
