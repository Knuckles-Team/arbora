"""Bearer check order and the cookie rule (ARBORA-IDENTITY-R017.4, R017.6)."""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import replace
from typing import Any, cast

import pytest

from arbora.security.bearer import (
    BearerRefusal,
    BearerRefused,
    person_token_seconds,
    service_token_seconds,
    verify_bearer,
)
from arbora.security.provider_claims import sign_in_clients
from tests.identity._bearer_fixture import JWKS, NOW, PROFILE, mint


def _refusal(token: str, **kwargs: Any) -> BearerRefusal:
    with pytest.raises(BearerRefused) as caught:
        verify_bearer(token, PROFILE, NOW, keys=kwargs.pop("keys", JWKS), **kwargs)
    return caught.value.refusal


@pytest.mark.spec("ARBORA-IDENTITY-R017.4")
def test_check_order_and_cookie_cannot_rescue_bearer() -> None:
    ok = verify_bearer(mint(), PROFILE, NOW, keys=JWKS)
    assert (ok.subject, ok.tenant, ok.client) == ("usr:ada", "tenant:one", "cli:one")
    assert ok.scopes == ("kg:read", "kg:write")
    # Several faults at once: each earlier check wins over every later one.
    assert (
        _refusal(
            mint(
                forged=True, iss="https://x", aud="other", exp=NOW - 999, tenant_id=None
            )
        )
        is BearerRefusal.SIGNATURE_INVALID
    )
    assert (
        _refusal(mint(iss="https://x", aud="other", exp=NOW - 999, tenant_id=None))
        is BearerRefusal.ISSUER_UNKNOWN
    )
    assert _refusal(
        mint(iss=PROFILE.issuer, aud="other", exp=NOW - 999, tenant_id=None)
    ) is (BearerRefusal.AUDIENCE_MISMATCH)
    assert _refusal(mint(exp=NOW - 999, tenant_id=None)) is BearerRefusal.EXPIRED
    assert _refusal(mint(nbf=NOW + 999, tenant_id=None)) is BearerRefusal.NOT_YET_VALID
    assert _refusal(mint(tenant_id=None)) is BearerRefusal.TENANT_MISSING
    assert _refusal(mint(tenant_id="  ")) is BearerRefusal.TENANT_MISSING
    # The 30 s skew is fixed: 30 s past expiry is expired, 29 s is not.
    assert verify_bearer(mint(exp=NOW - 29), PROFILE, NOW, keys=JWKS)
    assert _refusal(mint(exp=NOW - 30)) is BearerRefusal.EXPIRED
    # A cookie is not an input: an invalid bearer stays refused whatever else is sent.
    assert _refusal("not-a-jwt") is BearerRefusal.SIGNATURE_INVALID
    assert _refusal("") is BearerRefusal.MISSING


@pytest.mark.spec("ARBORA-IDENTITY-R017.6")
def test_each_refusal_code_and_its_status() -> None:
    assert _refusal(mint(), keys=None) is BearerRefusal.AUTHORITY_UNAVAILABLE
    assert (
        _refusal(mint(), expected_tenant="tenant:two") is BearerRefusal.TENANT_MISMATCH
    )
    assert _refusal(mint(), revoked=lambda _claims: True) is BearerRefusal.REVOKED
    codes = {item.value for item in BearerRefusal}
    assert {
        "BEARER_MISSING",
        "BEARER_DUPLICATE_HEADER",
        "BEARER_SIGNATURE_INVALID",
        "BEARER_ISSUER_UNKNOWN",
        "BEARER_AUDIENCE_MISMATCH",
        "BEARER_TENANT_MISSING",
        "BEARER_EXPIRED",
        "BEARER_TOO_LONG_LIVED",
        "BEARER_NOT_YET_VALID",
        "BEARER_REVOKED",
        "TENANT_MISMATCH",
        "AUTHORITY_UNAVAILABLE",
    } == codes
    for item in BearerRefusal:
        expected = 503 if item is BearerRefusal.AUTHORITY_UNAVAILABLE else 401
        assert BearerRefused(item).status_code == expected
    bodies = {
        tuple(BearerRefused(item).public_body.items())
        for item in BearerRefusal
        if item is not BearerRefusal.AUTHORITY_UNAVAILABLE
    }
    assert len(bodies) == 1  # one uniform 401 body: the code is never an oracle


@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
def test_only_a_persons_token_may_live_longer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ARBORA_SIGN_IN_CLIENTS", raising=False)
    monkeypatch.setenv("WEBUI_OIDC_CLIENT_ID", "web")
    monkeypatch.delenv("ARBORA_PERSON_TOKEN_MINUTES", raising=False)
    long = replace(
        PROFILE,
        person_lifetime_seconds=person_token_seconds(),
        person_clients=sign_in_clients(),
    )

    def lives(seconds: int, **changes: Any) -> str:
        return mint(iat=NOW, exp=NOW + seconds, **changes)

    person = {"email": "ada@example.invalid", "azp": "web", "client_id": None}
    tool = {**person, "azp": "a-coding-tool"}
    bare = {"azp": "web", "client_id": None}
    for allowed in (person, tool, bare):
        assert verify_bearer(lives(5400, **allowed), long, NOW, keys=JWKS)
    service = {"sub": "reports", "azp": "reports", "client_id": None}
    delegated = {**person, "act": {"sub": "an-agent"}}
    refused = [
        (lives(5500, **person), long, "at most 120"),
        (lives(5400, **person), PROFILE, "5 are allowed"),
        (lives(5400, **delegated), long, "5 are allowed"),
        (lives(5400, **{**bare, "azp": "unlisted"}), long, "5 are allowed"),
        (lives(5400, **service), long, "5 are allowed"),
    ]
    for token, profile, said in refused:
        with pytest.raises(BearerRefused) as caught:
            verify_bearer(token, profile, NOW, keys=JWKS)
        assert caught.value.refusal is BearerRefusal.TOO_LONG_LIVED
        assert said in caught.value.sentence and token not in caught.value.sentence


# spec: ARBORA-IDENTITY-R009.3
@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
def test_a_service_token_may_live_longer_only_by_its_own_setting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ARBORA_SERVICE_TOKEN_MINUTES", raising=False)
    assert service_token_seconds() == 300
    monkeypatch.setenv("ARBORA_SERVICE_TOKEN_MINUTES", "60")
    longer = replace(PROFILE, service_lifetime_seconds=service_token_seconds())
    service: dict[str, Any] = {"sub": "reports", "azp": "reports", "client_id": None}
    hour: dict[str, Any] = {"iat": NOW, "exp": NOW + 3600}
    assert verify_bearer(mint(**hour, **service), longer, NOW, keys=JWKS)
    with pytest.raises(BearerRefused, match="TOO_LONG") as strict:
        verify_bearer(mint(**hour, **service), PROFILE, NOW, keys=JWKS)
    assert "raise ARBORA_SERVICE_TOKEN_MINUTES" in strict.value.sentence
    # Not a service in its own name: it acts for a person, is one, or shows nothing.
    others: tuple[dict[str, object], ...] = (
        {**service, "act": {"sub": "an-agent"}},
        {"email": "ada@example.invalid", "azp": "web", "client_id": None},
        {"azp": "unlisted", "client_id": None},
    )
    for other in others:
        stated: dict[str, Any] = {**hour, **other}
        with pytest.raises(BearerRefused, match="TOO_LONG"):
            verify_bearer(mint(**stated), longer, NOW, keys=JWKS)


@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
@pytest.mark.parametrize("minutes", ["4", "121", "an hour", "-5", "7.5"])
@pytest.mark.parametrize(
    ("setting", "seconds"),
    [
        ("ARBORA_PERSON_TOKEN_MINUTES", person_token_seconds),
        ("ARBORA_SERVICE_TOKEN_MINUTES", service_token_seconds),
    ],
)
def test_a_wrong_lifetime_refuses_the_start(
    minutes: str,
    setting: str,
    seconds: Callable[[], int],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(setting, minutes)
    with pytest.raises(ValueError, match=f"{setting} must be .* from 5 to 120"):
        seconds()


@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
def test_a_token_must_say_when_it_was_issued() -> None:
    for issued in (None, NOW + 31):
        assert _refusal(mint(iat=issued)) is BearerRefusal.NOT_YET_VALID


@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
def test_the_tenant_may_come_from_the_rule_for_this_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rule = [{"kind": "everyone", "value": "acme", "issuer": PROFILE.issuer}]
    monkeypatch.setenv("ARBORA_TENANT_RULES", json.dumps(rule))
    verified = verify_bearer(mint(tenant_id=None), PROFILE, NOW, keys=JWKS)
    assert verified.tenant == "acme"


@pytest.mark.spec("ARBORA-IDENTITY-R009.3")
def test_a_long_life_needs_a_directory_that_is_asked_at_each_request(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without one, disabling a person would not stop a token that is still valid."""
    from arbora.core.settings import RuntimeConfig
    from arbora.security.bearer import profile_from_settings
    from arbora.security.people import directory_people

    monkeypatch.setenv("AUTH_JWT_ISSUER", PROFILE.issuer)
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", PROFILE.audience)
    monkeypatch.setenv("AUTH_JWT_JWKS_URI", "https://idp.example/keys")
    monkeypatch.delenv("ARBORA_PERSON_TOKEN_MINUTES", raising=False)
    config = RuntimeConfig()
    before = profile_from_settings(config)
    assert before is not None and before.person_lifetime_seconds is None
    directory_people(config).bind(cast(Any, object()))
    after = profile_from_settings(config)
    assert after is not None and after.person_lifetime_seconds == 5400
