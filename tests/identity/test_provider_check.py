"""The setup says what the provider still has to be told (ARBORA-IDENTITY-R056)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.identity.cli import CommandRefused
from arbora.identity.issuer import ISSUER_KEY_RING_PATH
from arbora.identity.oidc_transport import HttpOidcTransport
from arbora.identity.own_keys import (
    KeyFiles,
    _new_signing_key,
    public_part,
    published_keys,
)
from arbora.identity.provider_check import (
    check_keys_apart,
    check_web_client,
    client_faults,
    token_life_advice,
)

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R056")

ISSUER = "https://idp.example/oauth2/default"
GOOD = {
    "iss": ISSUER,
    "aud": "arbora",
    "sub": "svc",
    "tenant_id": "acme",
    "scope": "identity:authenticate",
}


def _faults(broker: bool = True, **changes: Any) -> list[str]:
    claims = {k: v for k, v in {**GOOD, **changes}.items() if v is not None}
    return client_faults(claims, issuer=ISSUER, audience="arbora", broker=broker)


def test_a_client_that_is_set_up_has_no_fault() -> None:
    assert _faults() == _faults(aud=["arbora"]) == []
    assert _faults(broker=False, scope="kg:read", aud=["arbora", "x"]) == []


@pytest.mark.parametrize(
    ("changes", "said"),
    [
        ({"aud": None}, "no audience 'arbora'"),
        ({"aud": []}, "no audience 'arbora'"),
        ({"aud": ["arbora", "account"]}, "alone"),
        ({"iss": "https://idp.example"}, "AUTH_JWT_ISSUER"),
        ({"tenant_id": None}, "ARBORA_TENANT_RULES"),
        ({"scope": None}, "identity:authenticate"),
        ({"scope": "identity:authenticate kg:admin"}, "no other"),
    ],
)
def test_each_missing_thing_is_named(changes: dict[str, Any], said: str) -> None:
    (fault,) = _faults(**changes)
    assert said in fault


def test_an_opaque_token_is_named_as_such() -> None:
    (fault,) = client_faults({}, issuer=ISSUER, audience="arbora", broker=True)
    assert "JWT" in fault


class _Provider:
    def __init__(self, status: int) -> None:
        self.status = status
        self.asked: dict[str, Any] = {}

    async def __aenter__(self) -> _Provider:
        return self

    async def __aexit__(self, *_: Any) -> None:
        return None

    async def get(self, url: str, params: Any = None) -> Any:
        self.asked[url] = params
        body = {"issuer": ISSUER, "authorization_endpoint": ISSUER + "/authorize"}
        status = self.status if params else 200

        class Reply:
            status_code = status

            def json(self) -> Any:
                return body

        return Reply()


@pytest.mark.parametrize(
    ("status", "refused"), [(400, True), (200, False), (302, False)]
)
def test_a_refused_redirect_address_is_named(
    status: int, refused: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("WEBUI_OIDC_CLIENT_ID", "web")
    for name in ("WEBUI_OIDC_ISSUER", "WEBUI_OIDC_REDIRECT_URI"):
        monkeypatch.delenv(name, raising=False)
    config = SimpleNamespace(
        enable_web_ui=True,
        webui_origin="https://arbora.example",
        auth_jwt_issuer=ISSUER,
    )
    provider = _Provider(status)
    transport = HttpOidcTransport(lambda: provider)
    if refused:
        with pytest.raises(CommandRefused) as error:
            asyncio.run(check_web_client(config, transport))
        assert "https://arbora.example/auth/callback" in error.value.detail
    else:
        asyncio.run(check_web_client(config, transport))
    asked = provider.asked[ISSUER + "/authorize"]
    assert (asked["client_id"], asked["response_type"]) == ("web", "code")


@pytest.mark.parametrize(
    ("life", "said"),
    [(3600, "_TOKEN_MINUTES=60"), (5399, "=90"), (86400, "shorten them there")],
)
def test_the_setup_proposes_the_life_of_the_providers_tokens(
    life: int, said: str
) -> None:
    claims = {"iat": 1_000, "exp": 1_000 + life}
    people, services = token_life_advice(claims, 300, 300)
    assert (said in people, said in services) == (True, True)
    named = [text.partition("ARBORA_")[2][:7] for text in (people, services)]
    assert named == ["PERSON_", "SERVICE"]
    assert token_life_advice(claims, life, 300) == (services,)
    assert token_life_advice(claims, life, life) == ()


def test_every_refused_address_of_the_client_is_named(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("WEBUI_OIDC_CLIENT_ID", "web")
    for name in ("WEBUI_OIDC_ISSUER", "WEBUI_OIDC_REDIRECT_URI"):
        monkeypatch.delenv(name, raising=False)

    class OneAddress:
        async def refuses_client(
            self, _issuer: str, _client: str, address: str
        ) -> bool:
            return address.endswith("/auth/fresh/callback")

    config = SimpleNamespace(
        enable_web_ui=True,
        webui_origin="https://arbora.example",
        auth_jwt_issuer=ISSUER,
    )
    with pytest.raises(CommandRefused) as error:
        asyncio.run(check_web_client(config, OneAddress()))
    assert "https://arbora.example/auth/fresh/callback there" in error.value.detail
    assert "/auth/callback" not in error.value.detail


def test_arbora_never_signs_with_a_key_of_the_provider(tmp_path: Path) -> None:
    store = KeyFiles(tmp_path / "keys")
    ring = json.dumps({"active": _new_signing_key()})
    store.set(ISSUER_KEY_RING_PATH, ring)
    own = published_keys(store)["keys"][0]

    async def publishes(*keys: dict[str, Any]) -> dict[str, Any]:
        return {"keys": list(keys)}

    other = public_part(_new_signing_key())
    asyncio.run(check_keys_apart(lambda: publishes(other), lambda: store))
    # Under another key id it is still the same key.
    with pytest.raises(CommandRefused) as error:
        asyncio.run(
            check_keys_apart(
                lambda: publishes(other, {**own, "kid": "renamed"}), lambda: store
            )
        )
    assert error.value.code == "SETUP_KEY_SHARED"
    assert str(own["n"]) not in error.value.detail
