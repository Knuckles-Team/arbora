"""One audience-bound credential per forwarded call (ARBORA-IDENTITY-R032.1)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from joserfc import jwt
from joserfc.errors import JoseError

from arbora.security.forward_credential import (
    ForwardRefused,
    attach_forward_credential,
    forward_mode,
    mint_forward_credential,
    process_signing_key,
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
