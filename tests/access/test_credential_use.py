"""Scoped credential reuse models and behaviour (ARBORA-IDENTITY-R023.1, R023.2)."""

from __future__ import annotations

import asyncio

import pytest

from arbora.access.credential_use import (
    CredentialRefusal,
    CredentialRefused,
    CredentialUseGrant,
    CredentialUseRequest,
    resolve_credential,
)
from tests.identity._credential_fixture import CALLER, NOW, TOKEN, Ports, request


@pytest.mark.spec("ARBORA-IDENTITY-R023.1")
def test_models_round_trip_and_refuse_supplied_actor() -> None:
    req = request(scopes=("b", "a", "a"))
    assert req.scopes == ("a", "b")
    built = CredentialUseRequest.from_verified(
        CALLER,
        {
            "provider": "idp",
            "audience": "aud",
            "scopes": ["s"],
            "resource": "r",
            "operation": "o",
        },
        connector="mail-mcp",
        owner="ada",
    )
    assert (built.requesting_principal, built.owner_principal) == ("bob", "ada")
    for field in ("actor", "principal", "owner", "connector", "agent"):
        with pytest.raises(CredentialRefused) as caught:
            CredentialUseRequest.from_verified(
                CALLER, {"provider": "idp", field: "x"}, connector="mail-mcp"
            )
        assert caught.value.refusal is CredentialRefusal.REQUEST_INVALID
    with pytest.raises(CredentialRefused):
        request(scopes=())
    grant = CredentialUseGrant(req, "dec", 1, 2, "opaque")
    assert grant.token_profile == "opaque"
    with pytest.raises(CredentialRefused):
        CredentialUseGrant(req, "dec", 1, 2, "saml")


@pytest.mark.spec("ARBORA-IDENTITY-R023.2")
def test_the_account_is_read_only_under_a_grant_that_still_holds() -> None:
    ports = Ports()
    record = asyncio.run(resolve_credential(request(), ports))
    assert record["headers"] == {"Authorization": f"Bearer {TOKEN}"}
    assert (ports.decisions, ports.reads) == (1, 1)
    denied, over = Ports(granted=False), Ports()
    over.expires_at = int(NOW)
    for refused, code in (
        (denied, CredentialRefusal.REUSE_DENIED),
        (over, CredentialRefusal.EXPIRED),
    ):
        with pytest.raises(CredentialRefused) as caught:
            asyncio.run(resolve_credential(request(), refused))
        assert caught.value.refusal is code and refused.reads == 0
