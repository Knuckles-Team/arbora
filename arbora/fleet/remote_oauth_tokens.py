"""The provider of a person's account at a third-party server: what is declared of it, how arbora
discovers it, and what its token endpoint answers (ARBORA-HOST-R038.11, ARBORA-IDENTITY-R059)."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    field_validator,
    model_validator,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Bounds — explicit, numeric, never open-ended (lane contract: "Algorithmic
# and resource budget").
# ---------------------------------------------------------------------------
_MAX_DISCOVERY_RESPONSE_BYTES = 256 * 1024


_MAX_TOKEN_RESPONSE_BYTES = 1024 * 1024


_LOOPBACK = frozenset({"localhost", "127.0.0.1", "::1"})


# ---------------------------------------------------------------------------
# Errors — one exception type per fail-closed boundary, never a bare bool.
# ---------------------------------------------------------------------------
class OAuthProviderError(RuntimeError):
    """Unknown, disabled, or otherwise rejected provider registration."""


class OAuthDiscoveryError(RuntimeError):
    """RFC 9728 / RFC 8414 discovery failed, was malformed, or was inconsistent."""


class ResourceRefused(OAuthDiscoveryError):
    """The metadata of the server is about another address (RFC 9728, section 3.3)."""


def is_provider_address(url: str) -> bool:
    """Https, or a provider on this computer over http.

    Whether arbora may reach it at all is judged at each request (R059.5).
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
    except ValueError:
        return False
    on_this_computer = parts.scheme == "http" and host in _LOOPBACK
    return bool(host) and (parts.scheme == "https" or on_this_computer)


# ---------------------------------------------------------------------------
# 1. Provider registration — administrator-approved only.
# ---------------------------------------------------------------------------
class ProviderDescriptor(BaseModel):
    """One administrator-approved remote-MCP OAuth provider.

    Never constructed from caller-supplied request data — a
    :class:`ProviderRegistry` is populated only by deployment/administration code.
    Abstraction seam for "abstraction-first, no opinionation": nothing here is
    specific to one vendor's quirks; a provider is fully described by this model.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider_id: str = Field(min_length=1, max_length=128)
    resource_url: str = Field(
        min_length=1,
        max_length=2048,
        description="Exact remote MCP resource URL. Never a caller-supplied value.",
    )
    authorization_server_url: str | None = Field(
        default=None,
        max_length=2048,
        description=(
            "Explicit authorization-server issuer to use when the protected-resource "
            "metadata lists more than one. Unset picks the resource metadata's first "
            "entry."
        ),
    )
    client_id: str | None = Field(
        default=None,
        max_length=512,
        description=(
            "Pre-registered public PKCE client id for the deployment callback. "
            "Mutually exclusive with dynamic_client_registration=True — exactly "
            "one client-identity source is configured, never both."
        ),
    )
    dynamic_client_registration: StrictBool = Field(
        default=False,
        description=(
            "RFC 7591 opt-in: when true, client_id must be unset and is instead "
            "resolved once via Rfc7591DynamicClientRegistrar (or an injected "
            "DynamicClientRegistrar) and cached idempotently per provider_id."
        ),
    )
    scopes: tuple[str, ...] = Field(default_factory=tuple)
    enabled: StrictBool = Field(
        default=True,
        description="Whether people can connect an account there and calls use it.",
    )

    @field_validator("resource_url", "authorization_server_url")
    @classmethod
    def _an_address(cls, value: str | None) -> str | None:
        parts = urlsplit(value or "")
        if value is not None and (parts.username or not is_provider_address(value)):
            raise ValueError("must be an exact HTTPS URL without embedded credentials")
        return value

    @field_validator("client_id")
    @classmethod
    def _client_id_not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("client_id must not be blank")
        return value

    @model_validator(mode="after")
    def _require_exactly_one_client_identity_source(self) -> ProviderDescriptor:
        if self.dynamic_client_registration and self.client_id:
            raise ValueError(
                "dynamic_client_registration and a pre-registered client_id are "
                "mutually exclusive"
            )
        if not self.dynamic_client_registration and not self.client_id:
            raise ValueError(
                "client_id is required unless dynamic_client_registration is enabled"
            )
        return self


# ---------------------------------------------------------------------------
# 2. Discovery — RFC 9728 protected-resource, RFC 8414 authorization-server.
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ProtectedResourceMetadata:
    resource: str
    authorization_servers: tuple[str, ...]


@dataclass(frozen=True)
class AuthorizationServerMetadata:
    issuer: str
    authorization_endpoint: str
    token_endpoint: str
    code_challenge_methods_supported: tuple[str, ...]
    grant_types_supported: tuple[str, ...]
    registration_endpoint: str | None = None
    """RFC 7591 §2 dynamic-client-registration endpoint, when advertised. HTTPS-
    validated the same as every other discovered endpoint; ``None`` when the
    authorization server does not support DCR (a provider that also has no
    pre-registered ``client_id`` then fails closed at registration time, not
    silently)."""
    revocation_endpoint: str | None = None
    """RFC 7009, when the provider takes a token back."""
    issuer_promised: bool = False
    """RFC 9207: each answer of the provider names it as ``iss``."""


def _bounded_json_get(client: httpx.Client, url: str) -> dict[str, Any]:
    if not is_provider_address(url):
        raise OAuthDiscoveryError("discovery endpoint must be an exact HTTPS URL")
    try:
        with client.stream("GET", url, headers={"Accept": "application/json"}) as resp:
            resp.raise_for_status()
            body = bytearray()
            for chunk in resp.iter_bytes(65536):
                body.extend(chunk)
                if len(body) > _MAX_DISCOVERY_RESPONSE_BYTES:
                    raise OAuthDiscoveryError("discovery response exceeded its bound")
    except httpx.HTTPError as exc:
        raise OAuthDiscoveryError("discovery request failed") from exc
    try:
        payload = json.loads(bytes(body))
    except (ValueError, UnicodeDecodeError):
        raise OAuthDiscoveryError("discovery response was not valid JSON") from None
    if not isinstance(payload, dict):
        raise OAuthDiscoveryError("discovery response had an unexpected shape")
    return payload


def _protected_resource_metadata_url(resource_url: str) -> str:
    """RFC 9728 §3.1 well-known URI construction."""
    parsed = urlsplit(resource_url)
    path = parsed.path.rstrip("/")
    well_known = f"/.well-known/oauth-protected-resource{path}"
    return f"{parsed.scheme}://{parsed.netloc}{well_known}"


def _authorization_server_metadata_url(issuer: str) -> str:
    """RFC 8414 §3.1 well-known URI construction (insert before the issuer's path)."""
    parsed = urlsplit(issuer)
    path = parsed.path.rstrip("/")
    well_known = f"/.well-known/oauth-authorization-server{path}"
    return f"{parsed.scheme}://{parsed.netloc}{well_known}"


def _place(url: str) -> tuple[object, ...]:
    """Scheme, host and port of an address."""
    parts = urlsplit(url)
    port = parts.port or {"https": 443, "http": 80}.get(parts.scheme)
    return parts.scheme, parts.hostname, port


def _is_plain(url: str) -> bool:
    """An address without a login, a query and a fragment."""
    parts = urlsplit(url)
    return not any((parts.username, parts.password, parts.query, parts.fragment))


def _steps(url: str) -> list[str]:
    return urlsplit(url).path.rstrip("/").split("/")


def covers(resource: str, address: str) -> bool:
    """Whether ``resource`` is ``address``, or a place above it on the same server.

    Else a server could have a token made for another one, and get it.
    """
    if resource == address:
        return True
    try:
        same = _is_plain(resource) and _place(resource) == _place(address)
    except ValueError:
        return False
    above = _steps(resource)
    return same and _steps(address)[: len(above)] == above


def _require_this_server(resource: str, resource_url: str) -> None:
    if not covers(resource, resource_url):
        said = ascii(resource[:200])
        logger.warning("%s names another resource: %s", resource_url, said)
        raise ResourceRefused("the server names another resource than its own address")


def discover_protected_resource(
    client: httpx.Client, resource_url: str
) -> ProtectedResourceMetadata:
    """RFC 9728: fetch the protected-resource metadata for ``resource_url``.

    Raises:
        ResourceRefused: the metadata is about another resource.
    """
    metadata_url = _protected_resource_metadata_url(resource_url)
    payload = _bounded_json_get(client, metadata_url)
    resource = payload.get("resource")
    servers = payload.get("authorization_servers")
    if (
        not isinstance(resource, str)
        or not resource
        or not isinstance(servers, list)
        or not servers
        or not all(isinstance(s, str) and s for s in servers)
    ):
        raise OAuthDiscoveryError(
            "protected-resource metadata is missing resource/authorization_servers"
        )
    _require_this_server(resource, resource_url)
    return ProtectedResourceMetadata(
        resource=resource, authorization_servers=tuple(servers)
    )


def _require_https_endpoint(endpoint: str, message: str) -> None:
    """Fail closed with ``message`` unless ``endpoint`` is an HTTPS URL with a host."""
    if not is_provider_address(endpoint):
        raise OAuthDiscoveryError(message)


def _optional_endpoint(endpoint: object) -> str | None:
    """An endpoint that arbora can do without; one that it may not use counts as none."""
    usable = isinstance(endpoint, str) and is_provider_address(endpoint)
    return str(endpoint) if usable else None


def _check_registration_endpoint(registration_endpoint: object) -> None:
    """An advertised registration endpoint must be an HTTPS URL string."""
    if registration_endpoint is None:
        return
    if not isinstance(registration_endpoint, str):
        raise OAuthDiscoveryError(
            "authorization-server registration_endpoint is invalid"
        )
    _require_https_endpoint(
        registration_endpoint,
        "authorization-server registration_endpoint must be HTTPS",
    )


def _check_pkce_and_grant(challenge_methods: object, grant_types: object) -> None:
    """The server must support PKCE S256 and the authorization_code grant."""
    if not isinstance(challenge_methods, list) or "S256" not in challenge_methods:
        raise OAuthDiscoveryError("authorization server does not support PKCE S256")
    if not isinstance(grant_types, list) or "authorization_code" not in grant_types:
        raise OAuthDiscoveryError(
            "authorization server does not support the authorization_code grant"
        )


def same_issuer(one: str, other: str) -> bool:
    """Whether both name one provider: its metadata has one address with or without a slash."""
    return one.rstrip("/") == other.rstrip("/")


def _is_among(listed: Iterable[str], issuer: str) -> bool:
    return any(same_issuer(issuer, one) for one in listed)


def discover_authorization_server(
    client: httpx.Client,
    resource_metadata: ProtectedResourceMetadata,
    *,
    authorization_server_url: str | None = None,
) -> AuthorizationServerMetadata:
    """RFC 8414: fetch + validate the authorization-server metadata.

    Requires HTTPS, a matching issuer (issuer consistency — the returned ``issuer``
    field must equal the URL that was queried), the authorization_code grant, and
    PKCE S256 support. Any violation fails closed with :class:`OAuthDiscoveryError`.
    """
    listed = resource_metadata.authorization_servers
    issuer_url = authorization_server_url or listed[0]
    if not _is_among(listed, issuer_url):
        raise OAuthDiscoveryError(
            "configured authorization server is not among the resource's declared servers"
        )
    metadata_url = _authorization_server_metadata_url(issuer_url)
    payload = _bounded_json_get(client, metadata_url)

    issuer = payload.get("issuer")
    authorization_endpoint = payload.get("authorization_endpoint")
    token_endpoint = payload.get("token_endpoint")
    challenge_methods = payload.get("code_challenge_methods_supported") or []
    grant_types = payload.get("grant_types_supported") or [
        "authorization_code",
        "implicit",
    ]
    registration_endpoint = payload.get("registration_endpoint")

    if not isinstance(issuer, str) or not same_issuer(issuer, issuer_url):
        raise OAuthDiscoveryError("authorization-server issuer is inconsistent")
    if not isinstance(authorization_endpoint, str) or not isinstance(
        token_endpoint, str
    ):
        raise OAuthDiscoveryError("authorization-server metadata is incomplete")
    for endpoint in (authorization_endpoint, token_endpoint):
        _require_https_endpoint(
            endpoint, "authorization-server endpoints must be HTTPS"
        )
    _check_registration_endpoint(registration_endpoint)
    _check_pkce_and_grant(challenge_methods, grant_types)
    return AuthorizationServerMetadata(
        issuer=issuer,
        authorization_endpoint=authorization_endpoint,
        token_endpoint=token_endpoint,
        code_challenge_methods_supported=tuple(challenge_methods),
        grant_types_supported=tuple(grant_types),
        registration_endpoint=registration_endpoint,
        revocation_endpoint=_optional_endpoint(payload.get("revocation_endpoint")),
        issuer_promised=payload.get("authorization_response_iss_parameter_supported")
        is True,
    )


# ---------------------------------------------------------------------------
# The token endpoint: an answer, a refusal, or no answer.
# ---------------------------------------------------------------------------
class ProviderRefused(RuntimeError):
    """The provider said no. A new try with the same grant changes nothing."""


class ProviderUnanswered(RuntimeError):
    """The provider did not answer in a way that decides anything; try again."""


#: Error words of a provider that is only busy.
_BUSY = frozenset({"temporarily_unavailable", "server_error", "slow_down"})
_SAYS_NO = frozenset({400, 401, 403})


def _bounded_answer(response: httpx.Response) -> dict[str, Any]:
    body = bytearray()
    for chunk in response.iter_bytes(65536):
        body.extend(chunk)
        if len(body) > _MAX_TOKEN_RESPONSE_BYTES:
            raise ProviderUnanswered("the answer of the provider is too long")
    try:
        payload = json.loads(bytes(body))
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def _is_refusal(status: int, payload: Mapping[str, Any]) -> bool:
    """RFC 6749 names every refusal; a bare error page of a proxy is none."""
    said = payload.get("error")
    return status in _SAYS_NO and isinstance(said, str) and said not in _BUSY


def token_request(
    client: httpx.Client, endpoint: str, form: Mapping[str, str]
) -> dict[str, Any]:
    """What the token endpoint gives for ``form``; no text of it goes into an error.

    Raises:
        ProviderRefused: the provider refused the grant.
        ProviderUnanswered: it did not answer, or not with a token.
    """
    try:
        with client.stream("POST", endpoint, data=dict(form)) as response:
            payload, status = _bounded_answer(response), response.status_code
    except httpx.HTTPError as exc:
        raise ProviderUnanswered("the provider did not answer") from exc
    if _is_refusal(status, payload):
        raise ProviderRefused("the provider refused the grant")
    token = payload.get("access_token")
    if status != 200 or not isinstance(token, str) or not token:
        raise ProviderUnanswered("the provider answered without a token")
    return payload


def register_client(
    client: httpx.Client, found: AuthorizationServerMetadata, redirect_uri: str
) -> str:
    """RFC 7591: arbora as a public client of this provider, for one way back.

    A client secret that a server gives anyway is neither read nor kept.
    """
    if found.registration_endpoint is None:
        raise OAuthProviderError(
            "the provider registers no clients itself: give the client_id in the registration"
        )
    here = urlsplit(redirect_uri).scheme == "http"
    wish = {
        "client_name": "arbora",
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",  # nosec B105 - RFC 7591 method name
        "application_type": "native" if here else "web",
    }
    try:
        with client.stream("POST", found.registration_endpoint, json=wish) as response:
            given = _bounded_answer(response).get("client_id")
    except httpx.HTTPError as exc:
        raise ProviderUnanswered("the provider did not answer") from exc
    if not isinstance(given, str) or not given:
        raise OAuthProviderError("the provider registered no client for arbora")
    return given


def take_back(client: httpx.Client, endpoint: str, token: str, client_id: str) -> bool:
    """RFC 7009: the provider forgets ``token``; whether it said so."""
    form = {"token": token, "client_id": client_id}
    try:
        return client.post(endpoint, data=form).status_code == 200
    except httpx.HTTPError:
        logger.warning("the provider did not take a token back", exc_info=True)
        return False


__all__ = [
    "AuthorizationServerMetadata",
    "OAuthDiscoveryError",
    "OAuthProviderError",
    "ProtectedResourceMetadata",
    "ProviderDescriptor",
    "ProviderRefused",
    "ProviderUnanswered",
    "ResourceRefused",
    "covers",
    "discover_authorization_server",
    "discover_protected_resource",
    "is_provider_address",
    "register_client",
    "take_back",
    "token_request",
]
