"""Scoped credential reuse is composed into the fleet and called by the connect path.

ARBORA-IDENTITY-R023.2 and R023.3: landed means reachable, so the tests bind the ports with
the host's composition function and reach them through the multiplexer's remote-child
connect, with a recorded engine verdict and the account that the owner connected.
"""

from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.access.credential_use import CredentialRefused
from arbora.fleet import credential_reuse
from arbora.fleet.account_machine import AccountState
from arbora.fleet.account_store import Account
from arbora.fleet.connected_account import AccountAuth
from arbora.fleet.multiplexer import MCPMultiplexer
from arbora.fleet.oauth_brokers import RemoteOAuthBrokers
from arbora.fleet.state import FleetState
from arbora.security.actor_context import ActorContext, ActorType, SessionUse, use_actor
from arbora.security.secrets import SecretsClient
from tests._support import FakeSecretsBackend
from tests.fleet.catalog_fixture import _NeverRead

URL = "https://protected-mcp.example.com/mcp"
PROVIDER: dict[str, Any] = {
    "provider_id": "acme",
    "resource_url": URL,
    "client_id": "mux-public-client",
    "scopes": ("mcp:read",),
}
CFG = {
    "name": "acme-agent",
    "tool": "read",
    "oauth_provider": PROVIDER,
    "credential_owner": "person:owner",
}


def _actor() -> ActorContext:
    return ActorContext(
        actor_id="person:agent",
        actor_type=ActorType.HUMAN,
        tenant_id="tenant:one",
        authenticated=True,
        roles=("kg:read",),
        credential_expires_at=int(time.time()) + 3600,
        used_by=SessionUse.REQUEST,
    )


def _admit(verdict: str, monkeypatch: pytest.MonkeyPatch) -> Any:
    import medulla.generated.models as models

    class _Answer:
        def __init__(self, value: Any) -> None:
            self.value = value

        @classmethod
        def model_validate(cls, raw: Any) -> Any:
            return cls(
                SimpleNamespace(verdict=raw["verdict"], reason="r", decision_ref="d1")
            )

    monkeypatch.setattr(models, "FamilyAnswerCredentialReuse", _Answer, raising=False)
    asked: list[tuple] = []

    async def ask(kind: str, params: Any, tenant: str) -> dict:
        asked.append((kind, dict(params), tenant))
        return {"id": "record:1", "answer": {"verdict": verdict}}

    return ask, asked


def _compose(ask: Any, owner: str = "person:owner") -> MCPMultiplexer:
    """A fleet in which ``owner`` connected an account at the server."""
    store = SecretsClient(backend=FakeSecretsBackend())
    brokers = RemoteOAuthBrokers(choose_store=lambda: store)
    fleet = FleetState(oauth_brokers=brokers)
    assert credential_reuse.bind_credential_reuse(
        fleet, SimpleNamespace(decide_ask=ask)
    )
    broker = brokers.broker_for(CFG)
    account = Account(
        AccountState.CONNECTED,
        URL,
        access_token="owner-access",
        granted_scope="mcp:read",
        grant_revision="rev-1",
    )
    broker.accounts.connect(broker.key_for("tenant:one", owner), account, time.time())
    return MCPMultiplexer(_NeverRead(), fleet=fleet)


def _connect(mux: MCPMultiplexer) -> tuple[Any, Any]:
    with use_actor(_actor()):
        return asyncio.run(
            mux.transport._apply_remote_child_oauth_grant(dict(CFG), URL, None)
        )


@pytest.mark.spec("ARBORA-IDENTITY-R023.2")
@pytest.mark.spec("ARBORA-IDENTITY-R023.3")
def test_connect_reuses_the_owners_credential_under_an_engine_grant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ask, asked = _admit("admit", monkeypatch)
    headers, login = _connect(_compose(ask))
    assert headers is None and isinstance(login, AccountAuth)
    assert login._now.headers == {"Authorization": "Bearer owner-access"}
    kind, asks, tenant = asked[0]
    assert (kind, tenant) == ("credential_reuse", "tenant:one")
    assert (asks["owner"], asks["connector"]) == ("person:owner", "acme-agent")


@pytest.mark.spec("ARBORA-IDENTITY-R023.4")
def test_without_the_owners_account_no_session_opens_and_the_callers_own_is_not_used(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ask, _asked = _admit("admit", monkeypatch)
    with pytest.raises(CredentialRefused, match="INTERACTION_REQUIRED"):
        _connect(_compose(ask, owner="person:agent"))


@pytest.mark.spec("ARBORA-IDENTITY-R023.4")
def test_deny_abstain_and_an_unbound_fleet_open_no_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for verdict in ("deny", "abstain"):
        ask, _asked = _admit(verdict, monkeypatch)
        with pytest.raises(CredentialRefused, match="REUSE_DENIED"):
            _connect(_compose(ask))
    unbound = MCPMultiplexer(_NeverRead(), fleet=FleetState())
    with pytest.raises(CredentialRefused, match="PROVIDER_UNAVAILABLE"):
        _connect(unbound)


@pytest.mark.spec("ARBORA-IDENTITY-R023.4")
def test_a_host_without_a_secret_store_refuses_the_call_and_not_the_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("SECRETS_VAULT_URL", raising=False)
    ask, _asked = _admit("admit", monkeypatch)
    fleet = FleetState()
    assert credential_reuse.bind_credential_reuse(
        fleet, SimpleNamespace(decide_ask=ask)
    )
    with pytest.raises(CredentialRefused, match="PROVIDER_UNAVAILABLE"):
        _connect(MCPMultiplexer(_NeverRead(), fleet=fleet))
