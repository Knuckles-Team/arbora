"""What a reuse refuses and what it records (ARBORA-IDENTITY-R023.4, R023.5)."""

from __future__ import annotations

import asyncio

import pytest

from arbora.access.credential_use import (
    CredentialRefusal,
    CredentialRefused,
    resolve_credential,
)
from tests.identity._credential_fixture import TOKEN, Ports, request


@pytest.mark.spec("ARBORA-IDENTITY-R023.4")
@pytest.mark.parametrize("profile", ["jwt_oidc", "opaque"])
@pytest.mark.parametrize(
    "refusal",
    [CredentialRefusal.INTERACTION_REQUIRED, CredentialRefusal.PROVIDER_UNAVAILABLE],
)
def test_an_account_that_can_not_be_used_refuses_at_once(
    profile: str, refusal: CredentialRefusal
) -> None:
    """No call waits for a sign-in, and no other credential stands in."""
    ports = Ports(profile=profile)
    ports.refusal = CredentialRefused(refusal)
    with pytest.raises(CredentialRefused) as caught:
        asyncio.run(resolve_credential(request(), ports))
    assert str(caught.value) == refusal.value  # the code and no other text
    assert ports.reads == 1 and ports.events[0]["refusal_code"] == refusal.value


@pytest.mark.spec("ARBORA-IDENTITY-R023.5")
def test_evidence_fields_and_redaction() -> None:
    ports = Ports()
    asyncio.run(resolve_credential(request(), ports))
    [event] = ports.events
    expected = {
        "principal": "bob",
        "tenant": "t1",
        "client": "cli-b",
        "provider": "idp",
        "scopes": "mail.read",
        "resource": "mailbox:ada",
        "engine_decision_ref": "dec-1",
        "use": "cross_agent",
        "outcome": "ok",
    }
    assert {name: event[name] for name in expected} == expected
    assert TOKEN not in repr(ports.events)
    denied = Ports(granted=False)
    with pytest.raises(CredentialRefused):
        asyncio.run(resolve_credential(request(), denied))
    assert denied.events[0]["refusal_code"] == "REUSE_DENIED"
