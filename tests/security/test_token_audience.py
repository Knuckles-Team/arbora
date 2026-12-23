"""Every door refuses a token that does not say for whom it is (ARBORA-IDENTITY-R009.3)."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest
from joserfc import jwt
from joserfc.jwk import RSAKey

from arbora.security import bearer
from arbora.security.auth import TokenValidationError, _decode_jwt

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R009.3")

ISSUER, AUDIENCE = "https://idp.example", "arbora"
KEY = RSAKey.generate_key(2048, parameters={"kid": "k1"})
KEYS = {"keys": [KEY.as_dict(is_private=False)]}
#: A claim that is absent, empty, or another one's.
BAD: list[Any] = [None, "", [], [""], "other", ["other"]]


def _token(**changes: Any) -> str:
    now = int(time.time())
    claims = {
        "iss": ISSUER,
        "aud": AUDIENCE,
        "sub": "ann",
        "tenant_id": "acme",
        "iat": now,
        "exp": now + 60,
        **changes,
    }
    stated = {name: value for name, value in claims.items() if value is not None}
    return jwt.encode({"alg": "RS256", "kid": "k1"}, stated, KEY)


def _decode(token: str, issuer: Any = ISSUER, audience: Any = AUDIENCE) -> dict:
    return _decode_jwt(
        token, KEYS, issuer=issuer, audience=audience, algorithms=["RS256"]
    )


@pytest.mark.parametrize("claim", ["iss", "aud"])
@pytest.mark.parametrize("value", BAD)
def test_the_doors_refuse_a_token_without_issuer_or_audience(
    claim: str, value: Any
) -> None:
    assert _decode(_token())["sub"] == "ann"
    assert _decode(_token(aud=["x", AUDIENCE]))["sub"] == "ann"
    with pytest.raises(TokenValidationError) as refused:
        _decode(_token(**{claim: value}))
    assert refused.value.status_code == 401


@pytest.mark.parametrize("unset", [None, ""])
@pytest.mark.parametrize("setting", ["issuer", "audience"])
def test_an_unset_setting_refuses_and_leaves_no_check_out(
    setting: str, unset: Any
) -> None:
    with pytest.raises(TokenValidationError) as refused:
        _decode(_token(), **{setting: unset})
    assert refused.value.status_code == 500
    assert "AUTH_JWT_AUDIENCE" in refused.value.detail


@pytest.mark.parametrize("value", BAD)
def test_the_bearer_check_refuses_a_token_without_issuer_or_audience(
    value: Any,
) -> None:
    profile = bearer.BearerVerificationProfile(
        issuer=ISSUER, audience=AUDIENCE, key_authority="https://idp.example/keys"
    )

    def verify(**changes: Any) -> Any:
        return bearer.verify_bearer(
            _token(**changes), profile, now=time.time(), keys=KEYS
        )

    assert verify()
    for claim, refusal in (("iss", "ISSUER_UNKNOWN"), ("aud", "AUDIENCE_MISMATCH")):
        with pytest.raises(bearer.BearerRefused) as refused:
            verify(**{claim: value})
        assert refused.value.refusal is bearer.BearerRefusal[refusal]


@pytest.mark.parametrize("value", BAD)
def test_the_browser_sign_in_refuses_an_id_token_without_issuer_or_audience(
    value: Any,
) -> None:
    from arbora.identity.oidc import OidcTokenRefused, check_id_token_claims
    from arbora.identity.oidc_transport import _verified_claims

    def check(**changes: Any) -> None:
        claims = _verified_claims(_token(nonce="n", **changes), KEYS)
        check_id_token_claims(
            claims, issuer=ISSUER, audience=AUDIENCE, nonce="n", now=datetime.now(UTC)
        )

    check()
    for claim in ("iss", "aud"):
        with pytest.raises(OidcTokenRefused):
            check(**{claim: value})


@pytest.mark.parametrize(
    "unset", ["auth_jwt_issuer", "auth_jwt_audience", "kg_policy_version"]
)
def test_arbora_does_not_serve_without_the_settings_of_the_check(unset: str) -> None:
    from arbora.security.request_identity import apply_served_security_profile

    held = {
        "auth_jwt_issuer": ISSUER,
        "auth_jwt_audience": AUDIENCE,
        "kg_policy_version": "baseline-v1",
        "mcp_jwt_audience": AUDIENCE,
    }

    def serve(config: Any) -> None:
        apply_served_security_profile(
            "streamable-http", config, transport_auth_configured=True
        )

    serve(SimpleNamespace(**held))
    with pytest.raises(RuntimeError, match=unset.upper()):
        serve(SimpleNamespace(**{**held, unset: " "}))
