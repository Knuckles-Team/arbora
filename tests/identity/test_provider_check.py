"""The setup says what the provider still has to be told (ARBORA-IDENTITY-R056)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from arbora.identity.cli import CommandRefused
from arbora.identity.issuer import ISSUER_KEY_RING_PATH
from arbora.identity.own_keys import (
    KeyFiles,
    _new_signing_key,
    public_part,
    published_keys,
)
from arbora.identity.provider_check import (
    check_keys_apart,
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


@pytest.mark.parametrize(
    ("life", "said"),
    [
        (300, ""),
        (301, "live 6 minutes"),
        (3600, "live 60 minutes"),
    ],
)
def test_the_setup_says_when_the_providers_tokens_live_too_long(
    life: int, said: str
) -> None:
    advice = token_life_advice({"iat": 1_000, "exp": 1_000 + life})
    assert (said in advice) if said else advice == ""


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
