"""The identity broker's token against a real issuer on loopback (ARBORA-IDENTITY-R026.10)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.identity.broker_credential import (
    IdentityBroker,
    check_identity_broker,
    identity_broker,
)
from arbora.identity.broker_token import BrokerUnavailable, broker_token
from arbora.identity.engine import IdentityUnavailable
from arbora.identity.ports import sign_in_readiness
from arbora.security.key_cache import JwksCache

from ._token_issuer import AUDIENCE, CLIENT, SECRET, TokenIssuer

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R026.10")

UNAVAILABLE = {
    "sign_in": {"status": "unavailable", "reason": "IDENTITY_PROVIDER_UNAVAILABLE"}
}


@pytest.fixture
def issuer(monkeypatch: pytest.MonkeyPatch) -> Iterator[TokenIssuer]:
    made = TokenIssuer()
    for name, value in {
        "AUTH_JWT_ISSUER": made.url,
        "AUTH_JWT_JWKS_URI": f"{made.url}/jwks",
        "AUTH_JWT_AUDIENCE": AUDIENCE,
        "KG_POLICY_VERSION": "test-v1",
        "IDENTITY_BROKER_CLIENT_ID": CLIENT,
        "IDENTITY_BROKER_CLIENT_SECRET_REF": "env://BROKER_TEST_SECRET",
        "BROKER_TEST_SECRET": SECRET,
    }.items():
        monkeypatch.setenv(name, value)
    yield made
    made.stop()


def _broker(config: RuntimeConfig | None = None) -> IdentityBroker:
    config = config or RuntimeConfig()
    process = {"principal": "svc:process", "tenant": "acme", "audience": AUDIENCE}
    session = SimpleNamespace(tenant="acme", engine_verified_context=lambda: process)
    return identity_broker(config, JwksCache(config), lambda: session)


def _elapsed(broker: IdentityBroker) -> None:
    """Let the pause after a failed request be over."""
    broker._token._retry_at = 0.0


async def test_the_token_is_fetched_once_and_shared(issuer: TokenIssuer) -> None:
    config = RuntimeConfig()
    broker = _broker(config)
    claims = await broker()
    assert claims["principal"] == "svc:broker"
    assert claims["scopes"] == ["identity:authenticate"]
    await broker()
    # The web sign-in of the same host holds the same token.
    assert broker_token(config) is broker._token
    assert issuer.requests == [
        {"grant_type": ["client_credentials"], "audience": [AUDIENCE]}
    ]


async def test_parallel_logins_share_one_request(issuer: TokenIssuer) -> None:
    issuer.delay_s = 0.3
    broker = _broker()
    answers = await asyncio.gather(*(broker() for _ in range(20)))
    assert {answer["principal"] for answer in answers} == {"svc:broker"}
    assert len(issuer.requests) == 1


async def test_parallel_logins_share_one_failed_request(issuer: TokenIssuer) -> None:
    """While the issuer is away the waiting logins do not ask one after the other."""
    broker = _broker()
    await broker()
    issuer.stop()
    token = broker._token
    token._held, token._provider._token = "", None
    calls: list[float] = []
    mint = token._provider._mint_token

    def counted() -> Any:
        calls.append(time.monotonic())
        return mint()

    token._provider._mint_token = counted
    answers = await asyncio.gather(
        *(broker() for _ in range(20)), return_exceptions=True
    )
    assert all(isinstance(answer, BrokerUnavailable) for answer in answers)
    assert len(calls) == 1


async def test_the_token_is_renewed_before_it_ends(issuer: TokenIssuer) -> None:
    issuer.lifetime_s = 20  # shorter than the margin, so each login renews it
    broker = _broker()
    await broker()
    issuer.claims = {"sub": "svc:broker-2"}
    assert (await broker())["principal"] == "svc:broker-2"
    assert len(issuer.requests) == 2


async def test_a_valid_token_bridges_an_issuer_that_is_away(
    issuer: TokenIssuer,
) -> None:
    issuer.lifetime_s = 20
    broker = _broker()
    await broker()
    issuer.stop()
    assert (await broker())["principal"] == "svc:broker"
    assert await sign_in_readiness(broker) == {}


async def test_an_expired_token_is_never_used(issuer: TokenIssuer) -> None:
    issuer.lifetime_s = 2
    broker = _broker()
    await broker()
    issuer.stop()
    await asyncio.sleep(2.1)
    with pytest.raises(BrokerUnavailable):
        await broker()
    assert await sign_in_readiness(broker) == UNAVAILABLE


async def test_an_issuer_away_at_start_does_not_stop_the_boot(
    issuer: TokenIssuer,
) -> None:
    issuer.stop()
    broker = _broker()
    await check_identity_broker(broker, external=True)
    assert await sign_in_readiness(broker) == UNAVAILABLE
    with pytest.raises(BrokerUnavailable):
        await broker()

    issuer.start()
    _elapsed(broker)
    # The look at the readiness starts the next try; no login has to fail first.
    assert await sign_in_readiness(broker) == UNAVAILABLE
    assert broker._recheck is not None
    await broker._recheck
    assert await sign_in_readiness(broker) == {}
    assert (await broker())["principal"] == "svc:broker"


async def test_a_refused_client_is_reported_as_such(
    issuer: TokenIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("BROKER_TEST_SECRET", "another-secret")
    broker = _broker()
    await check_identity_broker(broker, external=True)
    refused = {"status": "unavailable", "reason": "IDENTITY_BROKER_CLIENT_REFUSED"}
    assert await sign_in_readiness(broker) == {"sign_in": refused}
    # The secret is read again at the next try, so a corrected one needs no restart.
    monkeypatch.setenv("BROKER_TEST_SECRET", SECRET)
    _elapsed(broker)
    assert (await broker())["principal"] == "svc:broker"


async def test_the_pause_grows_and_ends_with_an_answer(issuer: TokenIssuer) -> None:
    issuer.stop()
    now = [100.0]
    token = broker_token(RuntimeConfig())
    assert token is not None
    token._clock = lambda: now[0]
    pauses = []
    for _ in range(9):
        with pytest.raises(BrokerUnavailable):
            token.get()
        pauses.append(token._retry_at - now[0])
        now[0] = token._retry_at
    assert pauses == [1, 2, 4, 8, 16, 32, 60, 60, 60]
    issuer.start()
    assert token.get()
    assert token._failures == 0


@pytest.mark.parametrize(
    "claims",
    [
        {
            "roles": ["identity:authenticate", "kg:read"],
            "scope": "identity:authenticate kg:read",
        },
        {"sub": "svc:process"},
        {"tenant_id": "other"},
        {"aud": "other"},
    ],
)
async def test_a_wrong_broker_refuses_the_boot_and_each_renewal(
    issuer: TokenIssuer, claims: dict[str, Any]
) -> None:
    issuer.lifetime_s = 20
    broker = _broker()
    await broker()
    issuer.claims = claims
    with pytest.raises(IdentityUnavailable) as renewed:
        await broker()
    assert not isinstance(renewed.value, BrokerUnavailable)
    refused = {"status": "unavailable", "reason": "IDENTITY_BROKER_REFUSED"}
    assert await sign_in_readiness(broker) == {"sign_in": refused}
    with pytest.raises(IdentityUnavailable):
        await check_identity_broker(_broker(), external=True)


async def test_no_door_of_arbora_accepts_the_brokers_token(
    issuer: TokenIssuer,
) -> None:
    from arbora.security.auth import TokenValidationError
    from arbora.security.request_identity import actor_from_bearer_token

    issuer.claims = {"azp": CLIENT}
    broker = _broker()
    await broker()
    with pytest.raises(TokenValidationError):
        await actor_from_bearer_token(
            broker._token._held, keys=JwksCache(RuntimeConfig())
        )


async def test_the_brokers_secret_proves_no_own_call(issuer: TokenIssuer) -> None:
    from arbora.security.client_credentials import unverified_claims
    from arbora.security.own_process import (
        PROOF_HEADER,
        OwnCredentialRefused,
        OwnProcess,
        refuse_own_credential,
    )

    issuer.claims = {"azp": CLIENT}
    broker = _broker()
    await broker()
    token, config = broker._token._held, RuntimeConfig()
    holder: Any = OwnProcess(config)
    holder._secrets = lambda: {CLIENT: lambda: SECRET}
    proof = holder.proof(CLIENT, token, "POST", "/mcp")
    headers = [(PROOF_HEADER.encode(), proof.encode())]
    scope = {"method": "POST", "path": "/mcp", "headers": headers}
    claims = unverified_claims(token)
    assert holder.proves(claims, (token, "POST", "/mcp"), proof)
    with pytest.raises(OwnCredentialRefused):
        refuse_own_credential(config, claims, token, scope)


async def test_a_blocked_connection_pauses_like_a_failed_one(
    issuer: TokenIssuer, monkeypatch: pytest.MonkeyPatch
) -> None:
    broker = _broker()

    def blocked() -> str:
        raise RuntimeError("no outbound connection is allowed")

    monkeypatch.setattr(broker._token, "_fetch", blocked)
    await check_identity_broker(broker, external=True)
    assert await sign_in_readiness(broker) == UNAVAILABLE
    assert not broker._token.retry_due


@pytest.mark.parametrize("setting", ["KG_IDENTITY_OAUTH2", "OIDC_CLIENT_ID"])
def test_a_client_that_arbora_uses_elsewhere_is_no_broker(
    issuer: TokenIssuer, monkeypatch: pytest.MonkeyPatch, setting: str
) -> None:
    process = json.dumps({"client_id": CLIENT, "client_secret_ref": "env://OWN"})
    monkeypatch.setenv(setting, process if setting == "KG_IDENTITY_OAUTH2" else CLIENT)
    with pytest.raises(IdentityUnavailable, match="uses elsewhere"):
        _broker()


async def test_no_secret_and_no_token_leaves(
    issuer: TokenIssuer, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    issuer.lifetime_s = 2
    broker = _broker()
    await broker()
    held = broker._token._held
    issuer.stop()
    await asyncio.sleep(2.1)
    with pytest.raises(BrokerUnavailable) as failure:
        await broker()
    seen = caplog.text + str(failure.value) + repr(broker) + repr(broker._token)
    assert held and held not in seen and held.split(".")[2] not in seen
    assert SECRET not in seen and "BROKER_TEST_SECRET" not in seen


@pytest.mark.parametrize(
    ("client_id", "secret_ref"),
    [
        (CLIENT, ""),
        ("", "env://BROKER_TEST_SECRET"),
        (CLIENT, "synthetic-secret"),
        (CLIENT, "file:///tmp/key"),
    ],
)
def test_incomplete_client_settings_refuse_the_boot(
    issuer: TokenIssuer,
    monkeypatch: pytest.MonkeyPatch,
    client_id: str,
    secret_ref: str,
) -> None:
    monkeypatch.setenv("IDENTITY_BROKER_CLIENT_ID", client_id)
    monkeypatch.setenv("IDENTITY_BROKER_CLIENT_SECRET_REF", secret_ref)
    with pytest.raises(IdentityUnavailable) as refused:
        _broker()
    assert secret_ref == "" or secret_ref not in str(refused.value)
    assert refused.value.__cause__ is None
