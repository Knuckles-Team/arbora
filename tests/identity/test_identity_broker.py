"""The one identity broker: distinct from the process, exactly identity:authenticate."""

from __future__ import annotations

import asyncio
from contextlib import contextmanager
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.core.settings import RuntimeConfig
from arbora.identity.broker_credential import (
    IdentityBroker,
    check_identity_broker,
    identity_broker,
)
from arbora.identity.engine import IdentityUnavailable
from arbora.security.key_cache import JwksCache

from .test_browser_broker import broker_fixture as broker_fixture  # noqa: F401
from .test_issuer import synthetic_signing_key as synthetic_signing_key  # noqa: F401

pytestmark = pytest.mark.spec("ARBORA-IDENTITY-R026.9")


def _host(fixture: Any) -> IdentityBroker:
    process = SimpleNamespace(
        tenant="fixture-tenant", engine_verified_context=lambda: fixture.process
    )
    return IdentityBroker(
        "env://FIXTURE_BROKER",
        audience="fixture",
        keys=JwksCache(RuntimeConfig()),
        session=lambda: process,
    )


def test_no_credential_means_no_broker() -> None:
    config = SimpleNamespace(identity_broker_token_ref=None, auth_jwt_audience="a")
    unused_keys: Any = object()
    assert identity_broker(config, unused_keys, lambda: None) is None
    assert asyncio.run(check_identity_broker(None)) is None


def test_an_external_store_without_a_broker_refuses_the_boot() -> None:
    with pytest.raises(IdentityUnavailable, match="IDENTITY_BROKER_REQUIRED"):
        asyncio.run(check_identity_broker(None, external=True))
    asyncio.run(check_identity_broker(None, external=False))


def test_the_broker_holds_exactly_identity_authenticate(broker_fixture) -> None:  # noqa: F811
    broker_fixture.issue()
    claims = asyncio.run(_host(broker_fixture)())
    assert claims["scopes"] == ["identity:authenticate"]
    assert claims["principal"] != broker_fixture.process["principal"]
    asyncio.run(check_identity_broker(_host(broker_fixture)))


@pytest.mark.parametrize(
    "changes",
    [
        {"sub": "system:fixture"},
        {
            "roles": ["identity:authenticate", "kg:read"],
            "scope": "identity:authenticate kg:read",
        },
    ],
)
def test_a_broker_that_is_the_process_or_holds_more_refuses_the_boot(
    broker_fixture,  # noqa: F811
    changes: dict[str, Any],
) -> None:
    broker_fixture.issue(**changes)
    with pytest.raises(IdentityUnavailable):
        asyncio.run(check_identity_broker(_host(broker_fixture)))


async def test_a2a_external_login_goes_through_the_broker_client(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.a2a import run_delegation
    from arbora.security import anonymous

    seen: list[tuple[str, object]] = []

    @contextmanager
    def scope(client: object, claims: dict[str, Any]):
        seen.append(("bound", claims["principal"]))
        yield
        seen.append(("released", claims["principal"]))

    async def broker() -> dict[str, Any]:
        return {"principal": "svc:broker", "scopes": ["identity:authenticate"]}

    async def fake_send(client: object, body: object, graph: str) -> Any:
        seen.append(("sent", None))
        return SimpleNamespace(payload={"value": {"outcome": "ok"}})

    import medulla.generated.security as security

    monkeypatch.setattr(anonymous, "client_scope", scope)
    monkeypatch.setattr(security, "send_identity", fake_send)
    monkeypatch.setattr(security, "decode_identity", lambda answer: None)
    monkeypatch.setattr(run_delegation, "_client_and_graph", lambda _p: (object(), "g"))

    sender = run_delegation.engine_broker_sender(lambda: object(), broker)
    answer = await sender({"family": "credential", "op": "external_login"})

    assert answer == {"outcome": "ok"}
    assert seen == [
        ("bound", "svc:broker"),
        ("sent", None),
        ("released", "svc:broker"),
    ]
