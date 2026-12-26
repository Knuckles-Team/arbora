"""What arbora takes from a provider and from its registration (ARBORA-IDENTITY-R059.3).

Each control is shown on an input that it has to refuse. The answers come from a transport
inside the test; the whole way of a sign-in is in ``test_connected_account_store.py``.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from arbora.fleet.remote_oauth_tokens import (
    AuthorizationServerMetadata,
    OAuthDiscoveryError,
    OAuthProviderError,
    ProviderDescriptor,
    discover_authorization_server,
    discover_protected_resource,
    register_client,
)

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R059.3")

RESOURCE_URL = "https://mcp.example.com/remote"
ISSUER = "https://idp.example.com"
AUTH_ENDPOINT = "https://idp.example.com/authorize"
TOKEN_ENDPOINT = "https://idp.example.com/token"
REGISTRATION_ENDPOINT = "https://idp.example.com/register"


def enabled_provider(**overrides) -> ProviderDescriptor:
    fields: dict[str, Any] = dict(
        provider_id="acme",
        resource_url=RESOURCE_URL,
        client_id="broker-public-client",
        scopes=("mcp:read", "mcp:write"),
        enabled=True,
    )
    fields.update(overrides)
    return ProviderDescriptor(**fields)


def _resource_metadata_body(authorization_servers=(ISSUER,)) -> bytes:
    return json.dumps(
        {"resource": RESOURCE_URL, "authorization_servers": list(authorization_servers)}
    ).encode()


def _as_metadata_body(
    *,
    issuer=ISSUER,
    challenge_methods=("S256",),
    grant_types=("authorization_code",),
    registration_endpoint: str | None = None,
) -> bytes:
    body: dict = {
        "issuer": issuer,
        "authorization_endpoint": AUTH_ENDPOINT,
        "token_endpoint": TOKEN_ENDPOINT,
        "code_challenge_methods_supported": list(challenge_methods),
        "grant_types_supported": list(grant_types),
    }
    if registration_endpoint is not None:
        body["registration_endpoint"] = registration_endpoint
    return json.dumps(body).encode()


def _discovery_response(path: str, **as_metadata) -> httpx.Response | None:
    """The mock resource/AS discovery documents, or ``None`` for another path."""
    if path.startswith("/.well-known/oauth-protected-resource"):
        return httpx.Response(200, content=_resource_metadata_body())
    if path.startswith("/.well-known/oauth-authorization-server"):
        return httpx.Response(200, content=_as_metadata_body(**as_metadata))
    return None


def happy_path_handler(request: httpx.Request) -> httpx.Response:
    return _discovery_response(request.url.path) or httpx.Response(404)


class TestProviderRegistration:
    @pytest.mark.parametrize(
        "field,value",
        [
            ("resource_url", "http://mcp.example.com/remote"),
            ("authorization_server_url", "http://idp.example.com"),
            ("resource_url", "https://user:word@mcp.example.com/remote"),
        ],
    )
    def test_non_https_provider_fields_rejected(self, field, value):
        with pytest.raises(ValueError):
            enabled_provider(**{field: value})

    def test_client_id_required_unless_dynamic_registration_enabled(self):
        with pytest.raises(ValueError):
            enabled_provider(client_id=None, dynamic_client_registration=False)

    def test_client_id_and_dynamic_registration_are_mutually_exclusive(self):
        with pytest.raises(ValueError):
            enabled_provider(
                client_id="pre-registered", dynamic_client_registration=True
            )

    def test_blank_client_id_rejected(self):
        with pytest.raises(ValueError):
            enabled_provider(client_id="   ")

    def test_a_provider_on_this_computer_may_use_http(self):
        at = "http://127.0.0.1:8123/mcp"
        assert enabled_provider(resource_url=at).resource_url == at


class TestClientRegistration:
    def _found(self, endpoint: str | None) -> AuthorizationServerMetadata:
        return AuthorizationServerMetadata(
            issuer=ISSUER,
            authorization_endpoint=AUTH_ENDPOINT,
            token_endpoint=TOKEN_ENDPOINT,
            code_challenge_methods_supported=("S256",),
            grant_types_supported=("authorization_code",),
            registration_endpoint=endpoint,
        )

    def _register(self, endpoint: str | None, answer: Any) -> str:
        def handler(_request: httpx.Request) -> httpx.Response:
            return httpx.Response(201, json=answer)

        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            return register_client(client, self._found(endpoint), "https://a.example/b")

    def test_a_provider_without_the_endpoint_needs_a_client_id(self):
        with pytest.raises(OAuthProviderError, match="client_id"):
            self._register(None, {})

    @pytest.mark.parametrize("answer", [{}, {"client_id": ""}, {"client_id": 1}, []])
    def test_an_answer_without_a_client_registers_nothing(self, answer):
        with pytest.raises(OAuthProviderError):
            self._register(REGISTRATION_ENDPOINT, answer)

    def test_a_client_secret_is_not_taken(self):
        given = {"client_id": "c-1", "client_secret": "never-kept"}
        assert self._register(REGISTRATION_ENDPOINT, given) == "c-1"


class TestDiscovery:
    def test_happy_path(self):
        client = httpx.Client(transport=httpx.MockTransport(happy_path_handler))
        resource = discover_protected_resource(client, RESOURCE_URL)
        as_meta = discover_authorization_server(client, resource)
        assert as_meta.issuer == ISSUER
        assert "S256" in as_meta.code_challenge_methods_supported
        client.close()

    def test_malformed_json_rejected(self):
        def handler(request):
            return httpx.Response(200, content=b"not json at all {{{")

        client = httpx.Client(transport=httpx.MockTransport(handler))
        with pytest.raises(OAuthDiscoveryError):
            discover_protected_resource(client, RESOURCE_URL)
        client.close()

    def test_oversized_response_rejected(self):
        def handler(request):
            return httpx.Response(200, content=b"0" * (300 * 1024))

        client = httpx.Client(transport=httpx.MockTransport(handler))
        with pytest.raises(OAuthDiscoveryError):
            discover_protected_resource(client, RESOURCE_URL)
        client.close()

    def test_slow_unreachable_server_rejected(self):
        def handler(request):
            raise httpx.ReadTimeout("simulated slow authorization server")

        client = httpx.Client(transport=httpx.MockTransport(handler))
        with pytest.raises(OAuthDiscoveryError):
            discover_protected_resource(client, RESOURCE_URL)
        client.close()

    def test_issuer_mismatch_rejected(self):
        def handler(request):
            if request.url.path.startswith("/.well-known/oauth-protected-resource"):
                return httpx.Response(200, content=_resource_metadata_body())
            return httpx.Response(
                200,
                content=_as_metadata_body(issuer="https://a-different-idp.example.com"),
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        resource = discover_protected_resource(client, RESOURCE_URL)
        with pytest.raises(OAuthDiscoveryError, match="issuer"):
            discover_authorization_server(client, resource)
        client.close()

    def test_unsupported_pkce_rejected(self):
        def handler(request):
            if request.url.path.startswith("/.well-known/oauth-protected-resource"):
                return httpx.Response(200, content=_resource_metadata_body())
            return httpx.Response(
                200, content=_as_metadata_body(challenge_methods=("plain",))
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        resource = discover_protected_resource(client, RESOURCE_URL)
        with pytest.raises(OAuthDiscoveryError, match="PKCE"):
            discover_authorization_server(client, resource)
        client.close()

    def test_missing_authorization_code_grant_rejected(self):
        def handler(request):
            if request.url.path.startswith("/.well-known/oauth-protected-resource"):
                return httpx.Response(200, content=_resource_metadata_body())
            return httpx.Response(
                200, content=_as_metadata_body(grant_types=("implicit",))
            )

        client = httpx.Client(transport=httpx.MockTransport(handler))
        resource = discover_protected_resource(client, RESOURCE_URL)
        with pytest.raises(OAuthDiscoveryError, match="authorization_code"):
            discover_authorization_server(client, resource)
        client.close()

    def test_non_https_discovery_endpoint_rejected(self):
        client = httpx.Client(transport=httpx.MockTransport(happy_path_handler))
        with pytest.raises(OAuthDiscoveryError):
            discover_protected_resource(client, "http://mcp.example.com/remote")
        client.close()

    def test_redirect_response_is_never_followed(self):
        def handler(request):
            return httpx.Response(
                302, headers={"Location": "https://attacker.example/steal"}
            )

        client = httpx.Client(
            transport=httpx.MockTransport(handler), follow_redirects=False
        )
        with pytest.raises(OAuthDiscoveryError):
            discover_protected_resource(client, RESOURCE_URL)
        client.close()
