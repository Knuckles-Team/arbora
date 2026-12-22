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
        fixture.token,
        audience="fixture",
        keys=JwksCache(RuntimeConfig()),
        session=lambda: process,
    )


def test_no_credential_means_no_broker() -> None:
    config = SimpleNamespace(
        identity_broker_client_id=None,
        identity_broker_client_secret_ref=None,
        auth_jwt_audience="a",
    )
    unused_keys: Any = object()
    assert identity_broker(config, unused_keys, lambda: None) is None
    assert asyncio.run(check_identity_broker(None)) is None


def test_an_external_store_without_a_broker_refuses_the_boot() -> None:
    with pytest.raises(IdentityUnavailable, match="IDENTITY_BROKER_REQUIRED"):
        asyncio.run(check_identity_broker(None, external=True))
    asyncio.run(check_identity_broker(None, external=False))


def test_the_process_claims_are_those_of_the_hosts_session() -> None:
    from tests.security.test_session_delegation_claim import _session

    host = _session()
    unused: Any = None
    broker = IdentityBroker(unused, audience="a", keys=unused, session=lambda: host)
    assert broker.process_claims() == host.engine_verified_context()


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


def test_the_a2a_broker_of_a_network_host_reads_the_bound_process_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A network host binds only the door slot; the request fallback stays empty."""
    from arbora.identity import ports
    from arbora.mcp_server.host_context import build_host_context

    sessions: list[Any] = []

    def build(_config: Any, _keys: Any, session: Any) -> str:
        sessions.append(session)
        return "broker"

    monkeypatch.setattr(ports, "identity_broker", build)
    host = build_host_context()
    # One broker per host: the object the A2A door serves with is the one the boot checks.
    assert host.runs.identity_broker == "broker"
    authority = host.authority
    authority.bind_door_session("process")

    assert authority.session() is None
    assert [session() for session in sessions] == ["process"]


async def test_a_login_without_a_process_identity_is_refused_not_a_fault(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.a2a import run_delegation
    from arbora.a2a.engine_principal import EnginePrincipals
    from arbora.a2a.run_delegation import engine_broker_sender
    from arbora.core.a2a_errors import A2ADelegationUnavailable

    unused_token: Any = object()
    broker = IdentityBroker(
        unused_token,
        audience="fixture",
        keys=JwksCache(RuntimeConfig()),
        session=lambda: None,
    )
    with pytest.raises(IdentityUnavailable, match="PROCESS_IDENTITY_UNAVAILABLE"):
        await broker()

    monkeypatch.setattr(run_delegation, "_client_and_graph", lambda _p: (object(), "g"))
    actor = SimpleNamespace(
        actor_id="user-1",
        roles=(),
        groups=(),
        session_ref="s1",
        credential_expires_at=None,
    )
    session = SimpleNamespace(actor=actor, tenant="acme")
    principals = EnginePrincipals(
        engine_broker_sender(lambda: object(), broker), idp_id="idp"
    )
    with pytest.raises(A2ADelegationUnavailable):
        await principals.resolve(session)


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
