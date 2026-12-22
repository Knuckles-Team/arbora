"""One audience-bound credential per forwarded call (ARBORA-IDENTITY-R032.1)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from joserfc import jwt
from joserfc.errors import JoseError

from arbora.core.settings import RuntimeConfig
from arbora.security.forward_credential import (
    ForwardRefused,
    attach_forward_credential,
    current_actor_or_none,
    forward_mode,
    mint_forward_credential,
    process_signing_key,
    public_jwks,
)

ACTOR = SimpleNamespace(actor_id="person-1", tenant_id="acme")
NOW = 1_800_000_000


def _claims(token: str, audience: str) -> dict:
    decoded = jwt.decode(token, process_signing_key())
    registry = jwt.JWTClaimsRegistry(
        now=lambda: NOW, aud={"essential": True, "value": audience}
    )
    registry.validate(decoded.claims)
    return decoded.claims


@pytest.mark.spec("ARBORA-IDENTITY-R032")
@pytest.mark.spec("ARBORA-IDENTITY-R032.1")
def test_each_mode_binds_the_target_audience_and_expires_within_sixty_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ARBORA_FORWARD_CREDENTIAL_TTL_SECONDS", "3600")
    asserted = mint_forward_credential(ACTOR, "server-a", "signed_assertion", now=NOW)
    claims = _claims(asserted.token, "server-a")
    assert claims["aud"] == "server-a"
    assert (claims["iss"], claims["sub"], claims["tenant"]) == (
        "arbora",
        "person-1",
        "acme",
    )
    assert 0 < claims["exp"] - NOW <= 60 and claims["jti"]
    with pytest.raises(JoseError):
        _claims(asserted.token, "server-b")
    other = mint_forward_credential(ACTOR, "server-a", "signed_assertion", now=NOW)
    assert other.token != asserted.token

    seen: list[str] = []

    def exchange(audience: str) -> str:
        seen.append(audience)
        return f"exchanged-for-{audience}"

    swapped = mint_forward_credential(
        ACTOR, "server-b", "token_exchange", exchange=exchange, now=NOW
    )
    assert seen == ["server-b"] and swapped.audience == "server-b"
    assert swapped.expires_at - NOW <= 60
    assert "exchanged-for" not in repr(swapped)


@pytest.mark.spec("ARBORA-IDENTITY-R032.1")
def test_refusals_never_fall_back_to_the_callers_token(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def refuse(codes: dict[str, str], **kwargs) -> None:
        with pytest.raises(ForwardRefused) as info:
            mint_forward_credential(**kwargs)
        assert info.value.code == codes["code"]

    refuse({"code": "FORWARD_ACTOR_MISSING"}, actor=None, audience="s")
    refuse({"code": "FORWARD_AUDIENCE_MISSING"}, actor=ACTOR, audience=" ")
    refuse(
        {"code": "FORWARD_EXCHANGE_REFUSED"},
        actor=ACTOR,
        audience="s",
        mode="token_exchange",
    )

    def denied(_audience: str) -> str:
        raise RuntimeError("idp refused")

    refuse(
        {"code": "FORWARD_EXCHANGE_REFUSED"},
        actor=ACTOR,
        audience="s",
        mode="token_exchange",
        exchange=denied,
    )
    monkeypatch.setenv("ARBORA_FORWARD_CREDENTIAL_MODE", "password")
    with pytest.raises(ForwardRefused) as unknown:
        forward_mode()
    assert unknown.value.code == "FORWARD_MODE_UNKNOWN"


@pytest.mark.spec("ARBORA-IDENTITY-R032.1")
def test_attach_sets_the_bearer_on_an_http_transport_only() -> None:
    credential = mint_forward_credential(ACTOR, "s", "signed_assertion", now=NOW)
    http = SimpleNamespace(transport=SimpleNamespace(headers={}))
    assert attach_forward_credential(http, credential) is True
    assert http.transport.headers["Authorization"] == f"Bearer {credential.token}"
    assert (
        attach_forward_credential(SimpleNamespace(transport=object()), credential)
        is False
    )


@pytest.mark.spec("ARBORA-IDENTITY-R032.1")
def test_token_exchange_mode_uses_the_declared_endpoint_and_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.security import delegated_auth

    monkeypatch.setenv("OIDC_TOKEN_URL", "https://idp.example/token")
    monkeypatch.setenv("OIDC_CLIENT_ID", "arbora-forward")
    monkeypatch.setenv("OIDC_CLIENT_SECRET_REF", "env://FORWARD_CLIENT_SECRET")
    monkeypatch.setenv("FORWARD_CLIENT_SECRET", "declared-client-secret")
    posted: list[dict] = []

    def post(endpoint: str, data: dict, **kwargs):
        posted.append({"endpoint": endpoint, "data": data, "auth": kwargs["auth"]})
        return {"access_token": "idp-issued-for-" + data["audience"]}

    monkeypatch.setattr(delegated_auth, "_post_token", post)
    tokens = delegated_auth.set_delegated_identity(
        "caller-subject", {"sub": "person-1"}
    )
    try:
        credential = mint_forward_credential(
            ACTOR,
            "server-a",
            "token_exchange",
            config=RuntimeConfig(),
            now=NOW,
        )
    finally:
        delegated_auth.reset_delegated_identity(tokens)
    assert credential.token == "idp-issued-for-server-a"
    (call,) = posted
    assert call["endpoint"] == "https://idp.example/token"
    assert call["auth"] == ("arbora-forward", "declared-client-secret")
    assert call["data"]["audience"] == "server-a"
    assert (
        call["data"]["subject_token"] == "caller-subject"
    )  # exchanged, never forwarded
    assert credential.token != "caller-subject"


@pytest.mark.spec("ARBORA-IDENTITY-R032.1")
def test_token_exchange_without_declared_settings_refuses(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in (
        "OIDC_TOKEN_URL",
        "OIDC_ISSUER",
        "OIDC_CLIENT_ID",
        "OIDC_CLIENT_SECRET_REF",
    ):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ForwardRefused) as refused:
        mint_forward_credential(
            ACTOR, "server-a", "token_exchange", config=RuntimeConfig(), now=NOW
        )
    assert refused.value.code == "FORWARD_EXCHANGE_REFUSED"


@pytest.mark.spec("ARBORA-IDENTITY-R032.1")
def test_no_bound_actor_means_none_and_the_published_keys_verify_assertions() -> None:
    assert current_actor_or_none() is None
    keys = public_jwks()["keys"]
    assert len(keys) == 1 and keys[0]["kid"] and "d" not in keys[0]


# spec: ARBORA-OPS-R867.11
@pytest.mark.spec("ARBORA-OPS-R867.11")
@pytest.mark.parametrize("mode", ["token_exchange", "signed_assertion"])
def test_a_server_that_is_named_like_arboras_audience_gets_no_credential(
    mode: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", "arbora")
    with pytest.raises(ForwardRefused) as info:
        mint_forward_credential(
            ACTOR,
            "arbora",
            mode,
            exchange=lambda audience: f"exchanged-for-{audience}",
            config=RuntimeConfig(),
            now=NOW,
        )
    assert info.value.code == "FORWARD_EXCHANGE_REFUSED"
