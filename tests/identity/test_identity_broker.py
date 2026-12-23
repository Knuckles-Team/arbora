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

#: Nothing here asks from when on a person's tokens count.
UNUSED: Any = object()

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


async def test_a_login_without_a_process_identity_is_refused_not_a_fault() -> None:
    from arbora.identity.people_directory import EngineDirectory
    from arbora.security.people import DirectoryPeople, PersonRefused

    unused_token: Any = object()
    broker = IdentityBroker(
        unused_token,
        audience="fixture",
        keys=JwksCache(RuntimeConfig()),
        session=lambda: None,
    )
    with pytest.raises(IdentityUnavailable, match="PROCESS_IDENTITY_UNAVAILABLE"):
        await broker()

    async def connect() -> Any:
        return object()

    directory = EngineDirectory(
        connect, "g", broker=broker, process=dict, cutoffs=UNUSED
    )
    people = DirectoryPeople(
        directory,
        idp_id="idp",
        issuer="https://idp.example",
        tenant=lambda: "acme",
        clients=frozenset(),
    )
    with pytest.raises(PersonRefused) as refused:
        request = {"subject": "ada", "session_token": "t"}
        await people._ask(directory.sign_in(request))
    assert refused.value.code == "IDENTITY_UNAVAILABLE"


async def test_each_directory_call_has_its_own_right_and_no_session_stays_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.identity.people_directory import EngineDirectory
    from arbora.security import anonymous

    bound: list[str] = []
    seen: list[tuple[str, str]] = []

    @contextmanager
    def scope(client: object, claims: dict[str, Any]):
        bound.append(claims["principal"])
        yield
        bound.pop()

    async def broker() -> dict[str, Any]:
        return {"principal": "svc:broker", "scopes": ["identity:authenticate"]}

    async def connect() -> Any:
        return object()

    async def fake_send(client: object, body: Any, graph: str) -> Any:
        op = body["op"]
        seen.append((op["op"], bound[-1]))
        if op["op"] == "external_login" and op["request"]["subject"] == "late":
            raise TimeoutError
        principal = "usr:1" if op["op"] == "external_login" else None
        value = {"outcome": "ok", "principal_id": principal}
        return SimpleNamespace(payload={"kind": "x", "value": value})

    import medulla.generated.security as security

    monkeypatch.setattr(anonymous, "client_scope", scope)
    monkeypatch.setattr(security, "send_identity", fake_send)
    monkeypatch.setattr(security, "decode_identity", lambda answer: None)
    directory = EngineDirectory(
        connect,
        "g",
        broker=broker,
        process=lambda: {"principal": "svc:host"},
        cutoffs=UNUSED,
    )
    signed_in = await directory.sign_in({"subject": "ada", "session_token": "t"})
    assert signed_in["principal_id"] == "usr:1"
    assert await directory.linked("idp", "ada") is None
    with pytest.raises(TimeoutError):
        await directory.sign_in({"subject": "late", "session_token": "t"})
    assert seen == [
        ("external_login", "svc:broker"),
        ("revoke", "svc:broker"),
        ("resolve_link", "svc:host"),
        ("external_login", "svc:broker"),
        ("revoke", "svc:broker"),
    ]
