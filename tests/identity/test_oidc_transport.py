"""The HTTP side of the OIDC code flow against a mock issuer (ARBORA-IDENTITY-R009.2.3)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from arbora.identity.engine import IdentityUnavailable
from arbora.identity.oidc_transport import HttpOidcTransport

ISSUER = "https://idp.invalid/realm"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _jwks(kid: str = "k1") -> dict[str, object]:
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
    return {"keys": [{**jwk, "kid": kid, "alg": "RS256", "use": "sig"}]}


def _document(userinfo: Any) -> dict[str, str]:
    document = {
        "issuer": ISSUER,
        "authorization_endpoint": ISSUER + "/authorize",
        "token_endpoint": ISSUER + "/token",
        "jwks_uri": ISSUER + "/jwks",
        "end_session_endpoint": ISSUER + "/logout",
    }
    return document | ({"userinfo_endpoint": ISSUER + "/me"} if userinfo else {})


def _issuer(
    token_status: int = 200,
    signing_key: Any = KEY,
    kid: str = "k1",
    *,
    stated: Mapping[str, Any] = MappingProxyType({}),
    access: Any = None,
    userinfo: Any = None,
):
    """``access`` is claims for a signed access token or an opaque text."""
    seen: list[httpx.Request] = []

    def signed(facts: Any) -> Any:
        if not isinstance(facts, dict):
            return facts
        claims = {"iss": ISSUER, "sub": "alice", **facts}
        return jwt.encode(claims, signing_key, algorithm="RS256", headers={"kid": kid})

    tokens = {
        "id_token": signed({"nonce": "n", **stated}),
        "access_token": signed(access),
    }
    answers = {
        "openid-configuration": (200, _document(userinfo)),
        "token": (token_status, tokens),
        "jwks": (200, _jwks()),
    }

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        name = request.url.path.rpartition("/")[2]
        if name == "me":
            assert request.headers["authorization"].startswith("Bearer ")
            return userinfo
        status, body = answers[name]
        return httpx.Response(status, json=body)

    transport = HttpOidcTransport(
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(handle))
    )
    return transport, seen


def _exchange(transport: HttpOidcTransport):
    return asyncio.run(
        transport.exchange(
            ISSUER,
            client_id="c",
            client_secret="s",
            code="code-1",
            verifier="v" * 64,
            redirect_uri="https://console.invalid/auth/oidc/callback",
        )
    )


@pytest.mark.spec("ARBORA-IDENTITY-R009.2.3")
def test_exchange_sends_the_verifier_and_returns_signature_verified_claims() -> None:
    transport, seen = _issuer()
    exchanged = _exchange(transport)
    assert exchanged.claims["sub"] == "alice" and exchanged.id_token.count(".") == 2
    form = next(r for r in seen if r.url.path.endswith("/token")).content.decode()
    assert (
        "code_verifier=" + "v" * 64 in form and "grant_type=authorization_code" in form
    )
    assert (
        asyncio.run(transport.authorization_endpoint(ISSUER)) == ISSUER + "/authorize"
    )
    assert asyncio.run(transport.end_session_endpoint(ISSUER)) == ISSUER + "/logout"


@pytest.mark.spec("ARBORA-IDENTITY-R009.2.3")
def test_a_forged_unknown_key_or_refused_code_is_a_permission_refusal() -> None:
    forger = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    with pytest.raises(PermissionError):
        _exchange(_issuer(signing_key=forger)[0])
    with pytest.raises(PermissionError):
        _exchange(_issuer(kid="other")[0])
    with pytest.raises(PermissionError):
        _exchange(_issuer(token_status=400)[0])


@pytest.mark.spec("ARBORA-IDENTITY-R009.2.3")
def test_a_discovery_document_for_another_issuer_is_unavailable() -> None:
    transport, _ = _issuer()
    with pytest.raises(IdentityUnavailable):
        asyncio.run(transport.authorization_endpoint("https://other.invalid/realm"))


@pytest.mark.spec("ARBORA-IDENTITY-R009.2.3")
def test_a_provider_that_does_not_answer_is_unavailable(
    caplog: pytest.LogCaptureFixture,
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    transport = HttpOidcTransport(
        lambda: httpx.AsyncClient(transport=httpx.MockTransport(refuse))
    )
    with pytest.raises(IdentityUnavailable):
        asyncio.run(transport.authorization_endpoint(ISSUER))
    assert "the OIDC provider does not answer (ConnectError)" in caplog.text


@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
@pytest.mark.parametrize("place", ["id", "access", "userinfo"])
def test_tenant_and_groups_are_found_in_each_of_the_three_places(place: str) -> None:
    facts = {"tenant_id": "acme", "groups": ["staff"]}
    each: dict[str, dict[str, Any]] = {
        "id": {"stated": facts, "access": "opaque"},
        "access": {"access": facts},
        "userinfo": {
            "access": "opaque",
            "userinfo": httpx.Response(200, json={"sub": "alice", **facts}),
        },
    }
    transport, seen = _issuer(**each[place])
    claims = _exchange(transport).claims
    assert (claims["tenant_id"], claims["groups"]) == ("acme", ["staff"])
    assert claims["nonce"] == "n"
    called = [request.url.path for request in seen]
    assert (ISSUER.removeprefix("https://idp.invalid") + "/me" in called) is (
        place == "userinfo"
    )


@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
def test_an_earlier_place_wins_and_another_persons_answer_is_refused() -> None:
    transport, _ = _issuer(
        stated={"groups": ["staff"]},
        access={"groups": ["admins"], "tenant_id": "acme", "nonce": "other"},
    )
    claims = _exchange(transport).claims
    assert (claims["groups"], claims["tenant_id"], claims["nonce"]) == (
        ["staff"],
        "acme",
        "n",
    )
    transport, _ = _issuer(access={"sub": "bob", "groups": ["admins"]})
    assert "groups" not in _exchange(transport).claims
    transport, _ = _issuer(access={"azp": "other-client", "groups": ["admins"]})
    assert "groups" not in _exchange(transport).claims
    transport, _ = _issuer(access={"azp": "c", "aud": "a-service", "groups": ["x"]})
    assert _exchange(transport).claims["groups"] == ["x"]
    mallory = httpx.Response(200, json={"sub": "bob", "groups": ["admins"]})
    transport, _ = _issuer(access="opaque", userinfo=mallory)
    with pytest.raises(PermissionError):
        _exchange(transport)


@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
def test_an_outage_of_the_userinfo_endpoint_takes_no_role_away() -> None:
    transport, _ = _issuer(access="opaque", userinfo=httpx.Response(503))
    with pytest.raises(IdentityUnavailable):
        _exchange(transport)


@pytest.mark.parametrize(
    ("issuer", "endpoint", "allowed"),
    [
        ("https://idp.invalid", "https://idp.invalid/authorize", True),
        ("https://idp.invalid", "http://idp.invalid/authorize", False),
        ("https://idp.invalid", "http://127.0.0.1:8080/authorize", False),
        ("http://127.0.0.1:8080", "http://127.0.0.1:8080/authorize", True),
        ("http://[::1]:8080", "http://[::1]:8080/authorize", True),
        ("http://127.0.0.1:8080", "http://idp.invalid/authorize", False),
        ("http://127.0.0.1:8080", "http://localhost:8080/authorize", False),
        ("http://localhost:8080", "http://localhost:8080/authorize", False),
        ("http://127.idp.invalid", "http://127.idp.invalid/authorize", False),
        ("http://127.0.0.1:8080", None, False),
    ],
)
def test_only_a_provider_on_this_machine_may_use_plain_http(
    issuer: str, endpoint: str | None, allowed: bool
) -> None:
    answer = {"issuer": issuer, "authorization_endpoint": endpoint}
    transport = HttpOidcTransport(
        lambda: httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _: httpx.Response(200, json=answer))
        )
    )
    asked = transport.authorization_endpoint(issuer)
    if allowed:
        assert asyncio.run(asked) == endpoint
    else:
        with pytest.raises(IdentityUnavailable, match="authorization_endpoint"):
            asyncio.run(asked)
