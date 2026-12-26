"""A server with accounts of its own is opened with the account of the person who asks.

The accounts themselves are tested in ``test_connected_account_store.py``. This file holds
what the fleet adds (ARBORA-IDENTITY-R059.4, ARBORA-FLEET-R101): without an account nothing is
opened and no other credential stands in, a token goes to the registered address only, and
what one person sees of such a server is never kept for another.
"""

from __future__ import annotations

import contextlib
import json
import time
from unittest.mock import MagicMock

import httpx
import pytest

from arbora.fleet import child_transport as _mod_child_transport
from arbora.fleet.account_machine import AccountState
from arbora.fleet.account_store import Account, SignInNeeded
from arbora.fleet.connected_account import AccountAuth
from arbora.fleet.discovery_authority import (
    OAuthGrantBinding,
    TenantLocalDiscoveryBinding,
)
from arbora.fleet.oauth_brokers import RemoteOAuthBrokers
from arbora.fleet.remote_oauth_tokens import OAuthProviderError
from arbora.security.actor_context import ActorContext, ActorType, SessionUse, use_actor
from arbora.security.secrets import SecretsClient
from arbora.security.session import (
    GraphSession,
    suspend_session,
    use_session,
)
from tests._support import FakeSecretsBackend
from tests.fleet.catalog_fixture import multiplexer_from_fixture
from tests.fleet.external_support import declare

RESOURCE_URL = "https://protected-mcp.example.com/mcp"
REBOUND_URL = "https://attacker-controlled.example.com/mcp"


def _synthetic_value(*parts: str) -> str:
    """Build a deterministic test-only credential from scanner-safe fragments."""
    return "".join(parts)


ACCESS_TOKEN = _synthetic_value("at-", "valid-for-", "this-principal")


def verified_actor(actor_id="user-a", tenant_id="tenant-1") -> ActorContext:
    return ActorContext(
        actor_id=actor_id,
        actor_type=ActorType.HUMAN,
        tenant_id=tenant_id,
        authenticated=True,
        roles=("kg:read",),
        used_by=SessionUse.REQUEST,
    )


def verified_session(actor: ActorContext) -> GraphSession:
    return GraphSession(
        actor=actor,
        tenant=actor.tenant_id,
        scopes=frozenset({"kg:read"}),
        graph=actor.tenant_id,
        policy_version="test",
        audience="test",
    )


def _provider_cfg(**overrides) -> dict:
    fields = dict(
        provider_id="acme",
        resource_url=RESOURCE_URL,
        client_id="mux-public-client",
        scopes=("mcp:read",),
        enabled=True,
    )
    fields.update(overrides)
    return fields


def _keep_account(
    brokers: RemoteOAuthBrokers, actor: ActorContext, *, expires_in: float = 3600.0
) -> None:
    """``actor`` connected an account at the server before."""
    broker = brokers.broker_for({"name": "acme", "oauth_provider": _provider_cfg()})
    now = time.time()
    account = Account(
        AccountState.CONNECTED,
        RESOURCE_URL,
        access_token=ACCESS_TOKEN,
        expires_at=now + expires_in,
        granted_scope="mcp:read",
        grant_revision="revision-a",
    )
    key = broker.key_for(actor.tenant_id, actor.actor_id)
    broker.accounts.connect(key, account, now)


def _fresh_brokers() -> RemoteOAuthBrokers:
    store = SecretsClient(backend=FakeSecretsBackend())
    return RemoteOAuthBrokers(choose_store=lambda: store)


@pytest.fixture
def brokers() -> RemoteOAuthBrokers:
    return _fresh_brokers()


def _multiplexer(tmp_path, owner: ActorContext | None = None):
    """A multiplexer whose fleet keeps accounts in memory, one of them of ``owner``."""
    mux = multiplexer_from_fixture(tmp_path / "c.json")
    brokers = mux._fleet.oauth_brokers
    brokers._choose = _fresh_brokers()._choose
    if owner is not None:
        _keep_account(brokers, owner)
    return mux


CFG = {"name": "acme", "oauth_provider": _provider_cfg()}


def test_non_gated_config_returns_none(brokers):
    assert brokers.grant({"headers": {"X-Foo": "bar"}}, RESOURCE_URL) is None
    assert brokers.grant({}, RESOURCE_URL) is None


def test_fails_closed_for_unauthenticated_actor(brokers):
    unauth = ActorContext(
        actor_id="anon",
        tenant_id="tenant-1",
        authenticated=False,
        used_by=SessionUse.REQUEST,
    )
    _keep_account(brokers, unauth)
    with use_actor(unauth), pytest.raises(PermissionError, match="verified person"):
        brokers.grant(CFG, RESOURCE_URL)


def test_fails_closed_without_an_account_and_after_its_end(brokers):
    actor = verified_actor()
    with use_actor(actor):
        with pytest.raises(SignInNeeded):
            brokers.grant(CFG, RESOURCE_URL)
        _keep_account(brokers, actor, expires_in=-10.0)
        with pytest.raises(SignInNeeded):
            brokers.grant(CFG, RESOURCE_URL)


def test_the_grant_names_the_account_and_shows_no_token(brokers):
    actor = verified_actor()
    _keep_account(brokers, actor)
    with use_actor(actor):
        headers, binding = brokers.grant(CFG, RESOURCE_URL)
    assert headers == {"Authorization": f"Bearer {ACCESS_TOKEN}"}
    assert isinstance(binding, OAuthGrantBinding)
    assert ACCESS_TOKEN not in binding.fingerprint and ACCESS_TOKEN not in repr(binding)


def test_rejects_rebound_endpoint(brokers):
    """The token goes to the registered address and to no other of the same entry."""
    actor = verified_actor()
    _keep_account(brokers, actor)
    with use_actor(actor):
        with pytest.raises(OAuthProviderError):
            brokers.grant(CFG, REBOUND_URL)
        assert brokers.grant(CFG, RESOURCE_URL)


@pytest.mark.parametrize(
    "other",
    [verified_actor(actor_id="user-b"), verified_actor(tenant_id="tenant-2")],
    ids=["person", "tenant"],
)
def test_the_account_of_somebody_else_is_never_used(brokers, other):
    _keep_account(brokers, verified_actor())
    with use_actor(other), pytest.raises(SignInNeeded):
        brokers.grant(CFG, RESOURCE_URL)


# ---------------------------------------------------------------------------
# Pool exclusion — an OAuth-gated server is never pool-mounted
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_start_child_skips_oauth_gated_server(tmp_path):
    mux = multiplexer_from_fixture(tmp_path / "c.json")
    cfg = {"url": RESOURCE_URL, "oauth_provider": _provider_cfg()}
    result = await mux._start_child("acme-remote", cfg)
    assert result is None
    assert "acme-remote" not in mux.children


# ---------------------------------------------------------------------------
# Probe-cache exclusion
# ---------------------------------------------------------------------------
def test_cache_probe_never_stores_oauth_gated_result(tmp_path):
    mux = multiplexer_from_fixture(tmp_path / "c.json")
    mux._catalog = {
        "acme-remote": {"url": RESOURCE_URL, "oauth_provider": _provider_cfg()}
    }
    mux.probe._cache_probe("acme-remote", {"tools": [{"name": "t"}], "error": None})
    assert "acme-remote" not in mux._probe_cache


def test_probe_cache_hit_always_misses_for_oauth_gated_server(tmp_path):
    mux = multiplexer_from_fixture(tmp_path / "c.json")
    mux._catalog = {
        "acme-remote": {"url": RESOURCE_URL, "oauth_provider": _provider_cfg()}
    }
    # Seed the cache directly (bypassing ``_cache_probe``'s own gate) to prove
    # ``_probe_cache_hit`` ALSO refuses to serve a stale/leaked entry, not just
    # that writes are suppressed.
    mux._probe_cache["acme-remote"] = {
        "tools": [],
        "error": None,
        "probed_at": time.time(),
    }
    assert mux.probe._probe_cache_hit("acme-remote") is None


def test_probe_cache_unaffected_for_ordinary_servers(tmp_path):
    mux = multiplexer_from_fixture(tmp_path / "c.json")
    mux._catalog = {"plain-remote": {"url": RESOURCE_URL}}
    mux.probe._cache_probe("plain-remote", {"tools": [], "error": None})
    assert "plain-remote" in mux._probe_cache
    assert mux.probe._probe_cache_hit("plain-remote") is not None


# ---------------------------------------------------------------------------
# End-to-end via probe_server: fail-closed discovery + endpoint-bound header
# ---------------------------------------------------------------------------
@contextlib.asynccontextmanager
async def _streams_cm(streams):
    yield streams


class _FakeSession:
    def __init__(self, recorder: list) -> None:
        self._recorder = recorder

    async def initialize(self):
        return None

    async def list_tools(self):
        result = MagicMock()
        result.tools = []
        return result


class _FakeSessionCM:
    def __init__(self, *a, **k):
        pass

    async def __aenter__(self):
        return _FakeSession([])

    async def __aexit__(self, *a):
        return False


@pytest.fixture
def remote_transport(monkeypatch):
    """Fake streamable-http transport, recording the httpx client each
    ``create_async_http_client`` call was built with -- so a test can inspect
    the ACTUAL headers the multiplexer would have sent, without a real
    network call. Mirrors ``tests/unit/mcp/test_multiplexer_transports.py``."""
    from arbora.core import transport as http_client_mod

    recorded_clients: list[dict] = []
    real_create_async_http_client = http_client_mod.create_async_http_client

    def _recording_create_async_http_client(**kwargs):
        recorded_clients.append(kwargs)
        return real_create_async_http_client(**kwargs)

    monkeypatch.setattr(
        http_client_mod, "create_async_http_client", _recording_create_async_http_client
    )

    def _client(*args, **kwargs):
        return _streams_cm(("r", "w"))

    monkeypatch.setattr(_mod_child_transport, "streamable_http_client", _client)
    monkeypatch.setattr(_mod_child_transport, "ClientSession", _FakeSessionCM)
    return recorded_clients


@pytest.fixture
def declared_provider() -> None:
    """The deployment gives this server its login provider."""
    declare({"acme": {"url": RESOURCE_URL, "oauth_provider": _provider_cfg()}})


@pytest.mark.asyncio
async def test_probe_server_fails_closed_without_grant_and_never_opens_a_transport(
    declared_provider, remote_transport, tmp_path
):
    mux = _multiplexer(tmp_path)
    cfg = {"url": RESOURCE_URL, "oauth_provider": _provider_cfg()}
    mux._catalog = {"acme-remote": cfg}
    with use_actor(verified_actor()):
        info = await mux.probe_server("acme-remote")
    assert info["tools"] == []
    assert info["error"]
    # The connect must never even have been attempted -- the grant check
    # happens before the transport is ever constructed.
    assert not remote_transport


@pytest.mark.asyncio
async def test_probe_server_with_grant_forwards_bearer_bound_to_the_endpoint(
    declared_provider, remote_transport, tmp_path
):
    actor = verified_actor()
    mux = _multiplexer(tmp_path, actor)
    cfg = {"url": RESOURCE_URL, "oauth_provider": _provider_cfg()}
    mux._catalog = {"acme-remote": cfg}
    with use_actor(actor):
        info = await mux.probe_server("acme-remote")
    assert info["error"] is None
    assert len(remote_transport) == 1
    login = remote_transport[0]["auth"].login
    request = httpx.Request("POST", RESOURCE_URL, json={})
    await anext(login.async_auth_flow(request))
    assert request.headers["authorization"] == f"Bearer {ACCESS_TOKEN}"
    # Never carried a fleet-global service credential alongside the
    # per-principal grant (the two credential lifetimes are never merged).
    assert isinstance(login, AccountAuth)
    assert "Authorization" not in (remote_transport[0].get("headers") or {})


def test_private_binding_sidechannel_rejects_public_catalog_spoof(tmp_path):
    """Grant authority is not a serializable/caller-populatable catalog field."""
    mux = multiplexer_from_fixture(tmp_path / "c.json")
    info = {"tools": [], "skills": [], "prompts": [], "error": None}
    binding = OAuthGrantBinding(
        tenant_id="tenant-1",
        principal_id="user-a",
        provider_id="acme",
        resource_url=RESOURCE_URL,
        audience=RESOURCE_URL,
        granted_scopes=("mcp:read",),
        key_version=1,
        grant_revision="revision-a",
    )
    mux.probe._record_discovery_binding("acme-remote", info, binding)

    # The public shape is ordinary JSON and a copied/caller-shaped dict cannot
    # inherit private authority merely by carrying the old field name.
    assert "_discovery_binding" not in info
    json.dumps(info)
    spoof = dict(info)
    spoof["_discovery_binding"] = binding
    assert mux.probe._take_discovery_bindings({"acme-remote": spoof}) == {}

    assert mux.probe._take_discovery_bindings({"acme-remote": info}) == {
        "acme-remote": binding
    }
    assert mux.probe._take_discovery_bindings({"acme-remote": info}) == {}


@pytest.mark.asyncio
async def test_local_probe_mints_tenant_visibility_without_public_metadata(
    declared_provider, remote_transport, tmp_path
):
    actor = verified_actor(tenant_id="tenant-local")
    mux = multiplexer_from_fixture(tmp_path / "c.json")
    mux._catalog = {"local": {"url": RESOURCE_URL}}

    with use_actor(actor), use_session(verified_session(actor)):
        info = await mux.probe_server("local")
        assert info["error"] is None
        assert "_discovery_binding" not in info
        json.dumps(info)
        bindings = mux.probe._take_discovery_bindings({"local": info})

    assert isinstance(bindings["local"], TenantLocalDiscoveryBinding)
    assert bindings["local"].tenant_id == "tenant-local"
    assert bindings["local"].authority == "tenant_local"
    spoof = dict(info)
    spoof["_discovery_binding"] = bindings["local"]
    assert mux.probe._take_discovery_bindings({"local": spoof}) == {}
    other = verified_actor(actor_id="other", tenant_id="other-tenant")
    with use_actor(other), use_session(verified_session(other)):
        assert mux.probe._take_discovery_bindings({"local": info}) == {}


def test_local_cache_binding_requires_verified_session(tmp_path):
    mux = multiplexer_from_fixture(tmp_path / "c.json")
    mux._catalog = {"local": {"url": RESOURCE_URL}}
    info = mux.probe._cache_probe(
        "local", {"tools": [], "skills": [], "prompts": [], "error": None}
    )
    with suspend_session():
        assert mux.probe._take_discovery_bindings({"local": info}) == {}
    failed = mux.probe._cache_probe(
        "local", {"tools": [], "skills": [], "prompts": [], "error": "unreachable"}
    )
    actor = verified_actor(tenant_id="tenant-local")
    with use_actor(actor), use_session(verified_session(actor)):
        assert mux.probe._take_discovery_bindings({"local": failed}) == {}


def test_failed_probe_purges_prior_local_binding_and_cache_authority(tmp_path):
    mux = multiplexer_from_fixture(tmp_path / "c.json")
    mux._catalog = {"local": {"url": RESOURCE_URL}}
    actor = verified_actor(tenant_id="tenant-local")
    with use_actor(actor), use_session(verified_session(actor)):
        info = mux.probe._cache_probe(
            "local", {"tools": [], "skills": [], "prompts": [], "error": None}
        )
        binding = TenantLocalDiscoveryBinding(tenant_id="tenant-local")
        mux.probe._record_discovery_binding("local", info, binding)
        assert mux.probe._take_discovery_bindings({"local": info}) == {"local": binding}

        failed = mux.probe._cache_probe(
            "local", {"tools": [], "skills": [], "prompts": [], "error": "unreachable"}
        )
        assert mux.probe._take_discovery_bindings({"local": failed}) == {}
        assert not any(
            record[0] == "local"
            for record in mux._local_discovery_cache_authority.values()
        )


def test_local_cache_binding_can_be_minted_on_verified_sync_thread(tmp_path):
    mux = multiplexer_from_fixture(tmp_path / "c.json")
    mux._catalog = {"local": {"url": RESOURCE_URL}}
    with suspend_session():
        info = mux.probe._cache_probe(
            "local", {"tools": [], "skills": [], "prompts": [], "error": None}
        )
    actor = verified_actor(tenant_id="tenant-local")
    with use_actor(actor), use_session(verified_session(actor)):
        mux.probe._bind_local_discovery_bindings({"local": info})
        bindings = mux.probe._take_discovery_bindings({"local": info})
    assert isinstance(bindings["local"], TenantLocalDiscoveryBinding)


@pytest.mark.asyncio
async def test_probe_server_result_never_cached_across_principals(
    declared_provider, remote_transport, tmp_path
):
    """The exact property the lane calls out: discovery legitimately varies
    per principal, so a snapshot from one caller is never served to another."""
    owner = verified_actor(actor_id="user-a")
    stranger = verified_actor(actor_id="user-b")
    mux = _multiplexer(tmp_path, owner)
    cfg = {"url": RESOURCE_URL, "oauth_provider": _provider_cfg()}
    mux._catalog = {"acme-remote": cfg}

    with use_actor(owner):
        info_owner = await mux.probe_server("acme-remote")
    assert info_owner["error"] is None
    assert "acme-remote" not in mux._probe_cache  # never cached, even on success

    with use_actor(stranger):
        info_stranger = await mux.probe_server("acme-remote")
    # The stranger gets their OWN honest fail-closed answer -- never the
    # owner's cached/leaked success. Their probe fails BEFORE a transport is
    # ever opened (no grant of their own), so ``remote_transport`` stays at
    # the owner's one successful connect -- proving the second call was a
    # genuine live re-evaluation for a DIFFERENT principal, not a served
    # cache hit that happened to also look like an error.
    assert info_stranger["error"]
    assert len(remote_transport) == 1


@pytest.mark.asyncio
async def test_probe_catalog_returns_plain_oauth_snapshot_and_private_binding(
    declared_provider, remote_transport, tmp_path
):
    actor = verified_actor()
    mux = _multiplexer(tmp_path, actor)
    mux._catalog = {
        "acme-remote": {"url": RESOURCE_URL, "oauth_provider": _provider_cfg()}
    }

    with use_actor(actor):
        catalog = await mux.probe_catalog()

    info = catalog["acme-remote"]
    assert "_discovery_binding" not in info
    json.dumps(info)
    bindings = mux.probe._take_discovery_bindings(catalog)
    assert bindings["acme-remote"].principal_id == actor.actor_id
