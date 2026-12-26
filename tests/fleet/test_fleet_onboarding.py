"""Fleet onboarding: register, attest and import each configured child catalog.

The EG transport is faked at ``client._send`` so the generated senders, models
and decoders run for real. Each child catalog is captured from an in-process
FastMCP server through the real SDK pack builder.
"""

from __future__ import annotations

import asyncio
import json
import threading
import time
from collections.abc import Callable
from functools import partial
from types import SimpleNamespace
from typing import Any

import pytest
from medulla import EngineResponseError
from scion_sdk.artifacts.delivered_pack import content_digest

from arbora.access.action_policy import ActionPolicies
from arbora.api.contracts.provisioning import _import_request
from arbora.fleet import onboarding as _onboarding_module
from arbora.fleet import onboarding_capture as _onboarding_capture
from arbora.fleet import onboarding_pass as _onboarding_pass
from arbora.fleet import onboarding_service as _onboarding_service
from arbora.fleet import serving_catalog
from arbora.fleet.catalog_refresh import refresh_serving_catalog
from arbora.fleet.declarations import Declarations
from arbora.fleet.onboarding import RENEW_MARGIN_MS, FleetOnboarding
from arbora.fleet.onboarding_capture import FleetEndpoint, fleet_endpoints
from arbora.fleet.onboarding_pass import OnboardingReport, onboard_fleet
from arbora.fleet.onboarding_service import (
    FleetOnboardingService,
    start_fleet_onboarding,
)
from arbora.fleet.pack_showing import PackShowing
from arbora.fleet.state import FleetState
from arbora.fleet.virtual_catalog import VirtualCatalog
from arbora.gateway.state import GatewayState
from arbora.mcp_server import production_ops_cli
from arbora.security.session import GraphSession
from arbora.semantic_provisioning import (
    REGISTRATIONS_AT_ONCE,
    ensure_server_registrations,
)
from tests._eg_fakes import AllowPolicy, FakeEgEngine, service_session

TENANT = "tenant-a"
GRAPH = "tenant__tenant-a__default"
NOW_MS = 1_800_000_000_000
OWNER = "principal:sha256:" + "e" * 64
SELF_URL = "https://arbora.example/mcp"
ALPHA = FleetEndpoint("alpha-mcp", "http://alpha-mcp.example/mcp")
BETA = FleetEndpoint("beta-mcp", "http://beta-mcp.example/mcp")


class _Registry(FakeEgEngine):
    """A fake EG engine answering the registry and catalog-authority ops."""

    def __init__(self, leases: dict[str, int] | None = None) -> None:
        super().__init__()
        self.leases = dict(leases or {})
        self.registers: list[tuple[dict[str, Any], str]] = []
        self.attested: list[str] = []
        self.list_error: Exception | None = None
        #: The servers whose registration the engine refuses.
        self.refuses: set[str] = set()
        #: What somebody else registered: the fields of a listed server.
        self.said: dict[str, dict[str, Any]] = {}
        #: connector -> (catalog binding dict, pack_digest hex) of its head.
        self.heads: dict[str, tuple[dict[str, Any], str]] = {}

    def _on_ListRegisteredServers(self, _params: Any, _key: Any) -> Any:
        if self.list_error is not None:
            raise self.list_error
        entries = [
            {
                "name": name,
                "url": SELF_URL if name == "arbora" else f"http://{name}/mcp",
                "transport": "streamable_http",
                "desired": "enabled",
                "resources": {},
                "ttl_secs": 86_400,
                "registered_at_ms": 1,
                "last_heartbeat_ms": 1,
                "lease_expires_at_ms": lease,
            }
            | self.said.get(name, {})
            for name, lease in sorted(self.leases.items())
        ]
        return {
            "schema_version": 1,
            "entries": entries,
            "next_cursor": None,
            "observed_at_ms": 1,
            "total_live": len(entries),
            "registry_revision": 3,
            "registry_digest": "3" * 64,
        }

    def _only_the_owner(self, name: str) -> None:
        if name in self.refuses:
            raise EngineResponseError("ACCESS_DENIED", "not the owner")

    def _on_RegisterServer(self, params: Any, key: Any) -> Any:
        self._only_the_owner(params["name"])
        self.registers.append((params, key))
        self.leases[params["name"]] = NOW_MS + params["ttl_secs"] * 1000
        return "registered"

    def _on_catalog_reconciliation_receipt(self, params: Any, _key: Any) -> Any:
        """A receipt issued just now: the freshness bound holds, nothing re-attests."""
        import time

        return {
            "tenant_id": params["op"]["request"]["tenant_id"],
            "catalog_generation": 1,
            "snapshot_digest": "0" * 64,
            "acknowledged_families": [
                "tools",
                "prompts",
                "resources",
                "resource_templates",
            ],
            "issued_at_ms": int(time.time() * 1000),
        }

    def _on_catalog_authority_status(self, _params: Any, _key: Any) -> Any:
        return None

    def _on_AgentComponent(self, _params: Any, _key: Any) -> Any:
        return {"entries": [], "next_cursor": None}

    def _on_attest_self_served_catalog(self, params: Any, _key: Any) -> Any:
        self.attested.append(params["op"]["request"]["server_name"])
        return {
            "configuration_revision": 1,
            "catalog_generation": 1,
            "snapshot_digest": "5" * 64,
            "child_connection_generation": 1,
            "authorization_scope_digest": "4" * 64,
        }

    def _on_catalog_request_owner_principal(self, _params: Any, _key: Any) -> Any:
        return OWNER

    def _on_describe(self, params: Any, _key: Any) -> Any:
        request = params["op"]["request"]
        return {
            "schema_version": 1,
            "tenant_id": TENANT,
            "outcomes": [
                {
                    "outcome": "accepted",
                    "connector": row["connector"],
                    "pack_digest": row["pack_digest"],
                    "agreement": "matches",
                }
                for row in request["statements"]
            ],
        }

    def _on_status(self, params: Any, _key: Any) -> Any:
        request = params["op"]["request"]
        connector = request["connector"]
        head_entry = self.heads.get(connector)
        head = None
        if head_entry is not None:
            catalog, digest = head_entry
            head = {
                "binding_revision": 1,
                "catalog": catalog,
                "committed_at_ms": 1,
                "content_digest": digest,
                "pack_digest": digest,
                "record_id": f"record:{connector}",
                "server_package_version": "1.0.0",
            }
        return {
            "connector": connector,
            "head": head,
            "importer": None,
            "last_receipt": None,
            "members": {"published": 0, "retired": 0, "withdrawn": 0},
            "projection": {"projection": "none"},
            "schema_version": 1,
            "tenant_id": request["tenant_id"],
            "warnings": [],
        }


class _RecordingSink:
    """Stands in for the SDK sink; resolves the real AU import authority."""

    imported: list[tuple[str, Any]] = []

    def __init__(self, _client: Any, authority: Any) -> None:
        self._authority = authority

    async def import_pack(
        self, pack: Any, *, allow_mass_withdrawal: bool = False
    ) -> Any:
        del allow_mass_withdrawal
        binding, _context = await self._authority(pack.connector)
        _RecordingSink.imported.append((pack.connector, binding))
        receipt = SimpleNamespace(binding_revision=1, pack_digest="6" * 64)
        return SimpleNamespace(result="imported", receipt=receipt)


def _session() -> GraphSession:
    return service_session(TENANT, GRAPH)


async def _served_pack(endpoint: FleetEndpoint, *, auth: Any = None) -> Any:
    """Capture a child catalog from an in-process server via the real SDK."""

    from fastmcp import FastMCP
    from scion_sdk.artifacts.served_pack import build_served_pack
    from scion_sdk.ports.session import TransportEndpoint
    from scion_sdk.transports.mcp import McpTransport

    server: FastMCP[object] = FastMCP(endpoint.name, version="1.0.0")

    @server.tool
    def lookup(query: str) -> str:
        """Look one record up.

        Version: 1.0.0
        """
        return query

    async with McpTransport().session(TransportEndpoint(in_process=server)) as session:
        return await build_served_pack(session, connector=endpoint.name)


def _decide_each(policy: Any, requests: Any) -> list[Any]:
    return [policy.decide(request) for request in requests]


@pytest.fixture
def eg(monkeypatch: pytest.MonkeyPatch) -> _Registry:
    registry = _Registry()
    monkeypatch.setattr(
        "arbora.access.action_policy.ActionPolicies.for_engine",
        lambda _self, _engine=None: AllowPolicy(),
    )
    monkeypatch.setattr(
        "arbora.api.contracts.provisioning.decide_group",
        _decide_each,
    )
    monkeypatch.setattr(
        "scion_sdk.sinks.medulla.MedullaSink",
        _RecordingSink,
    )
    monkeypatch.setattr(_onboarding_pass, "_child_auth", lambda *_: None)
    monkeypatch.setattr(
        _onboarding_pass, "self_served_connectors", lambda: ("arbora", "meristem")
    )
    _RecordingSink.imported = []
    return registry


def _onboarding(registry: _Registry, capture: Any = _served_pack) -> FleetOnboarding:
    return FleetOnboarding(
        engine=registry,
        session=_session(),
        capture=capture,
        declarations=Declarations(),
        action_policies=ActionPolicies(),
    )


def _run_in_session(coro: Any) -> Any:
    from arbora.security.session import use_session

    session = _session()
    with use_session(session):
        return asyncio.run(coro)


def test_endpoints_keep_only_enabled_streamable_http_servers() -> None:
    raw = json.dumps(
        {
            "mcpServers": {
                "zeta-mcp": {"url": "http://zeta/mcp", "transport": "streamable-http"},
                "alpha-mcp": {"url": "https://alpha/mcp"},
                "off-mcp": {"url": "http://off/mcp", "disabled": True},
                "stdio-mcp": {"command": "run-stdio"},
                "sse-mcp": {"url": "http://sse/sse", "transport": "sse"},
                "file-mcp": {"url": "file:///tmp/mcp"},
                "arbora": {"url": SELF_URL},
            }
        }
    ).encode()

    endpoints = fleet_endpoints(raw, exclude={"arbora"})

    assert endpoints == (
        FleetEndpoint("alpha-mcp", "https://alpha/mcp"),
        FleetEndpoint("zeta-mcp", "http://zeta/mcp"),
    )


@pytest.mark.spec("ARBORA-IDENTITY-R059")
def test_a_server_that_only_a_person_can_read_fails_no_deployment() -> None:
    """Arbora has no account there, so its command can not read the pack."""
    from arbora.deployment.production_ops import _of_people

    theirs = {"url": "http://n/mcp", "oauth_provider": {"provider_id": "n"}}
    servers = {"notes": theirs, "mail": {"url": "http://m/mcp"}}
    endpoints = fleet_endpoints(json.dumps({"mcpServers": servers}).encode())
    assert {item.name: item.of_a_person for item in endpoints} == {
        "notes": True,
        "mail": False,
    }
    assert _of_people({"notes": "MCPError", "mail": "MCPError"}, endpoints) == {
        "failed": {"mail": "MCPError"},
        "read_only_by_a_person": {"notes": "MCPError"},
    }


def test_configured_fleet_reads_the_active_arbora_directory(
    tmp_path, monkeypatch
) -> None:
    active = tmp_path / "active"
    active.mkdir()
    (active / "mcp_config.json").write_text(
        json.dumps({"mcpServers": {"alpha-mcp": {"url": "https://alpha/mcp"}}})
    )
    monkeypatch.setenv("ARBORA_CONFIG_DIR", f"  {active}  ")
    monkeypatch.setenv("MERISTEM_CONFIG_DIR", str(tmp_path / "legacy"))

    assert _onboarding_capture.configured_fleet_endpoints() == (
        FleetEndpoint("alpha-mcp", "https://alpha/mcp"),
    )


@pytest.mark.spec("ARBORA-FLEET-R028")
def test_renewal_reregisters_only_lapsing_or_absent_leases() -> None:
    registry = _Registry(
        leases={
            "fresh-mcp": NOW_MS + RENEW_MARGIN_MS + 1,
            "lapsing-mcp": NOW_MS + RENEW_MARGIN_MS - 1,
        }
    )
    endpoints = {
        "fresh-mcp": "http://fresh/mcp",
        "lapsing-mcp": "http://lapsing/mcp",
        "absent-mcp": "http://absent/mcp",
    }

    renewed = asyncio.run(
        ensure_server_registrations(
            registry, endpoints, renew_margin_ms=RENEW_MARGIN_MS, now_ms=NOW_MS
        )
    )

    assert renewed == ("lapsing-mcp", "absent-mcp")
    window = NOW_MS // RENEW_MARGIN_MS
    assert [key for _params, key in registry.registers] == [
        f"arbora:register-server:lapsing-mcp:http://lapsing/mcp:{window}",
        f"arbora:register-server:absent-mcp:http://absent/mcp:{window}",
    ]
    assert all(params["ttl_secs"] == 86_400 for params, _key in registry.registers)


@pytest.mark.spec("ARBORA-FLEET-R041.17.4")
def test_a_fleet_is_registered_at_once_and_within_the_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from medulla.generated import cluster

    running: list[int] = [0, 0]  # now, most

    async def slow_register(*_args: Any, **_named: Any) -> str:
        running[0] += 1
        running[1] = max(running)
        await asyncio.sleep(0.01)
        running[0] -= 1
        return "registered"

    monkeypatch.setattr(cluster, "send_register_server", slow_register)
    endpoints = {f"server-{n}": f"http://server-{n}/mcp" for n in range(40)}

    renewed = asyncio.run(
        ensure_server_registrations(_Registry(leases={}), endpoints, now_ms=NOW_MS)
    )

    assert renewed == tuple(endpoints)
    assert running == [0, REGISTRATIONS_AT_ONCE]


@pytest.mark.spec("ARBORA-FLEET-R028")
def test_provision_reregistration_issues_a_fresh_key_per_call() -> None:
    """A (re)registration outside a renewal window is a fresh issue.

    Reusing the idempotency key of an earlier, already committed issue is
    refused by the engine as IDEMPOTENCY_CONFLICT (the lease is re-derived
    server-side on every RegisterServer, so the new issue is not a byte
    identical replay of the old receipt). A live lease is still left
    untouched.
    """
    registry = _Registry(leases={})
    endpoints = {"absent-mcp": "http://absent/mcp"}

    renewed = asyncio.run(
        ensure_server_registrations(registry, endpoints, now_ms=NOW_MS)
    )
    assert renewed == ("absent-mcp",)
    first_key = registry.registers[0][1]
    assert first_key.startswith("arbora:register-server:absent-mcp:http://absent/mcp:")

    # The lease the first issue minted is live: no re-issue.
    registry.registers.clear()
    renewed = asyncio.run(
        ensure_server_registrations(registry, endpoints, now_ms=NOW_MS)
    )
    assert renewed == ()
    assert registry.registers == []

    # After the lease lapses, the engine's reaper drops the :Server row (EG
    # lists only live registrations) -- emulate that, then re-issue.
    registry.registers.clear()
    registry.leases.pop("absent-mcp", None)
    renewed = asyncio.run(
        ensure_server_registrations(
            registry, endpoints, now_ms=NOW_MS + 86_400 * 1_000 + 1
        )
    )
    assert renewed == ("absent-mcp",)
    second_key = registry.registers[0][1]
    assert second_key.startswith("arbora:register-server:absent-mcp:http://absent/mcp:")
    assert second_key != first_key


def test_fresh_store_pass_registers_attests_and_imports_each_server(
    eg: _Registry,
) -> None:
    report = _run_in_session(
        onboard_fleet(_onboarding(eg), (ALPHA, BETA), served_url=SELF_URL)
    )

    assert report.failed == {}
    assert sorted(report.onboarded) == ["alpha-mcp", "beta-mcp"]
    assert sorted(report.renewed) == [
        "alpha-mcp",
        "arbora",
        "beta-mcp",
        "meristem",
    ]
    registered = {params["name"]: params["url"] for params, _key in eg.registers}
    assert registered["alpha-mcp"] == ALPHA.url
    assert registered["arbora"] == SELF_URL
    assert eg.attested == ["alpha-mcp", "beta-mcp"]
    assert [connector for connector, _binding in _RecordingSink.imported] == [
        "alpha-mcp",
        "beta-mcp",
    ]
    assert all(
        binding.catalog_generation == 1 for _c, binding in _RecordingSink.imported
    )


def test_one_failing_server_never_stops_the_fleet(eg: _Registry) -> None:
    async def capture(endpoint: FleetEndpoint, *, auth: Any = None) -> Any:
        if endpoint is ALPHA:
            raise ConnectionError("alpha refused the session")
        return await _served_pack(endpoint, auth=auth)

    report = _run_in_session(onboard_fleet(_onboarding(eg, capture), (ALPHA, BETA)))

    assert report.onboarded == ["beta-mcp"]
    assert report.failed == {"alpha-mcp": "ConnectionError: alpha refused the session"}
    assert report.as_dict(private=True)["failed"] == {"alpha-mcp": "ConnectionError"}


def test_admitted_servers_renew_without_recapture(eg: _Registry) -> None:
    captured: list[str] = []

    async def capture(endpoint: FleetEndpoint, *, auth: Any = None) -> Any:
        captured.append(endpoint.name)
        return await _served_pack(endpoint, auth=auth)

    report = _run_in_session(
        onboard_fleet(_onboarding(eg, capture), (ALPHA, BETA), admitted={"alpha-mcp"})
    )

    assert captured == ["beta-mcp"]
    assert "alpha-mcp" in report.renewed


_HEAD_CATALOG = {
    "configuration_revision": 1,
    "catalog_generation": 1,
    "snapshot_digest": "5" * 64,
    "child_connection_generation": 1,
    "authorization_scope_digest": "4" * 64,
}
#: A lease nowhere near its renewal margin, so a test can isolate the
#: onboarding-digest signal from the unrelated lease-renewal signal.
_FAR_FUTURE_LEASE_MS = int(time.time() * 1000) + 30 * 86_400_000


async def _head_digest(endpoint: FleetEndpoint, catalog: dict[str, Any]) -> str:
    """The content digest EG would already store for ``endpoint``'s served pack."""

    del catalog  # the binding is no part of what the connector declares
    return content_digest(await _served_pack(endpoint))


def test_admitted_server_with_unchanged_pack_renews_without_reattest(
    eg: _Registry,
) -> None:
    """ARBORA-FLEET-R027: an already-admitted, unchanged server is never
    re-attested (which would hit EG's IDEMPOTENCY_CONFLICT); it is renewed.
    """

    digest = asyncio.run(_head_digest(ALPHA, _HEAD_CATALOG))
    eg.heads["alpha-mcp"] = (_HEAD_CATALOG, digest)
    eg.leases["alpha-mcp"] = _FAR_FUTURE_LEASE_MS

    report = _run_in_session(onboard_fleet(_onboarding(eg), (ALPHA, BETA)))

    assert report.failed == {}
    assert sorted(report.onboarded) == ["beta-mcp"]
    assert "alpha-mcp" in report.renewed
    assert eg.attested == ["beta-mcp"]
    assert [connector for connector, _binding in _RecordingSink.imported] == [
        "beta-mcp"
    ]


def test_admitted_server_with_changed_pack_imports_new_revision(
    eg: _Registry,
) -> None:
    """ARBORA-FLEET-R027: a changed pack is attested and imported, never
    skipped as if unchanged.
    """

    eg.heads["alpha-mcp"] = (_HEAD_CATALOG, "9" * 64)  # stale digest: content differs

    report = _run_in_session(onboard_fleet(_onboarding(eg), (ALPHA, BETA)))

    assert report.failed == {}
    assert sorted(report.onboarded) == ["alpha-mcp", "beta-mcp"]
    assert eg.attested == ["alpha-mcp", "beta-mcp"]
    assert sorted(c for c, _binding in _RecordingSink.imported) == [
        "alpha-mcp",
        "beta-mcp",
    ]


def test_onboard_renews_the_servers_lease_when_the_pack_is_unchanged(
    eg: _Registry,
) -> None:
    """ARBORA-FLEET-R027/R028: confirming an unchanged pack still calls the
    server's own lease renewal -- it does not just skip and relabel.

    Calls ``onboard`` directly (not through ``onboard_fleet``) so the pass's
    own up-front ``_renew_all`` cannot have already renewed this lease,
    proving the renewal call lives on the unchanged-pack path itself.
    """

    digest = asyncio.run(_head_digest(ALPHA, _HEAD_CATALOG))
    eg.heads["alpha-mcp"] = (_HEAD_CATALOG, digest)
    assert "alpha-mcp" not in eg.leases  # no lease yet: a renewal call is due

    changed = _run_in_session(_onboarding(eg).onboard(ALPHA, auth=None))

    assert changed is False
    assert eg.attested == []
    registered = {params["name"]: params["url"] for params, _key in eg.registers}
    assert registered["alpha-mcp"] == ALPHA.url


@pytest.mark.spec("ARBORA-FLEET-R041.16.1")
def test_a_pack_of_an_older_engine_is_imported_again(
    eg: _Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    from medulla.client import EngineResponseError

    status, refused = eg._on_status, []

    def older_form(params: Any, key: Any) -> Any:
        if _RecordingSink.imported:  # the import replaced the old rows
            return status(params, key)
        refused.append(params)
        raise EngineResponseError(
            "PACK_RECORD_UNDECODABLE", "schema version 2, current 3: re-import the pack"
        )

    monkeypatch.setattr(eg, "_on_status", older_form)
    report = _run_in_session(onboard_fleet(_onboarding(eg), (ALPHA,)))
    assert refused
    assert report.failed == {}
    assert report.onboarded == ["alpha-mcp"]


def test_other_engine_error_checking_status_stays_failed(eg: _Registry) -> None:
    """ARBORA-FLEET-R027: a non-conflict engine error is never treated as
    success; the server stays failed, not onboarded or renewed.
    """

    def broken_status(_params: Any, _key: Any) -> Any:
        raise RuntimeError("INTERNAL: status store unavailable")

    eg._on_status = broken_status  # type: ignore[method-assign,assignment]
    eg.leases["alpha-mcp"] = _FAR_FUTURE_LEASE_MS

    report = _run_in_session(onboard_fleet(_onboarding(eg), (ALPHA,)))

    assert "alpha-mcp" not in report.onboarded
    assert "alpha-mcp" not in report.renewed
    assert report.failed == {
        "alpha-mcp": "RuntimeError: INTERNAL: status store unavailable"
    }


def test_self_registrations_renew_at_their_live_url_without_a_served_url(
    eg: _Registry,
) -> None:
    eg.leases["arbora"] = 1

    report = _run_in_session(onboard_fleet(_onboarding(eg), ()))

    assert report.renewed == ["arbora"]
    assert eg.registers[0][0]["url"] == SELF_URL


@pytest.mark.spec("ARBORA-FLEET-R028")
def test_a_refused_registration_stops_that_server_alone(eg: _Registry) -> None:
    eg.refuses = {"alpha-mcp"}

    report = _run_in_session(
        onboard_fleet(_onboarding(eg), (ALPHA, BETA), served_url=SELF_URL)
    )

    assert list(report.failed) == ["alpha-mcp"]
    assert "ACCESS_DENIED" in report.failed["alpha-mcp"]
    assert report.onboarded == ["beta-mcp"]
    assert "alpha-mcp" not in report.renewed and "arbora" in report.renewed
    assert [connector for connector, _ in _RecordingSink.imported] == ["beta-mcp"]

    eg.refuses = set()
    again = _run_in_session(
        onboard_fleet(_onboarding(eg), (ALPHA, BETA), served_url=SELF_URL)
    )
    assert again.failed == {} and "alpha-mcp" in again.onboarded


@pytest.mark.spec("ARBORA-FLEET-R028")
def test_a_renewal_changes_nothing_that_somebody_else_registered() -> None:
    registry = _Registry(leases={"alpha-mcp": 1, "moved-mcp": 1})
    own = {"resources": {"api_token": "openbao://kv/alpha"}, "desired": "disabled"}
    registry.said = {"alpha-mcp": {**own, "transport": "sse"}, "moved-mcp": own}
    moved = {"alpha-mcp": "http://alpha-mcp/mcp", "moved-mcp": "http://elsewhere/mcp"}
    asyncio.run(
        ensure_server_registrations(
            registry, moved, renew_margin_ms=RENEW_MARGIN_MS, now_ms=NOW_MS
        )
    )
    same, new = (params for params, _key in registry.registers)
    assert json.loads(same["resources_json"]) == own["resources"]
    assert (same["transport"], same["desired"]) == ("sse", "disabled")
    assert (new["resources_json"], new["desired"]) == ("{}", "enabled")


def test_registry_outage_reports_and_captures_nothing(eg: _Registry) -> None:
    eg.list_error = ConnectionError("registry unavailable")

    report = _run_in_session(onboard_fleet(_onboarding(eg), (ALPHA,)))

    assert report.onboarded == [] and report.renewed == []
    assert report.failed == {"registry": "ConnectionError: registry unavailable"}


def test_missing_child_credential_reports_once(
    eg: _Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_identity() -> Any:
        raise RuntimeError("Outbound MCP service identity is incomplete")

    monkeypatch.setattr(_onboarding_pass, "_child_auth", no_identity)

    report = _run_in_session(onboard_fleet(_onboarding(eg), (ALPHA, BETA)))

    assert report.onboarded == []
    assert list(report.failed) == ["child-auth"]


class _Mux:
    def __init__(self, catalog: dict[str, Any], error: Exception | None = None):
        self.fleet = FleetState()
        self.catalog = catalog
        self.admitted: Callable[[], frozenset[str]] = lambda: frozenset(self.catalog)
        self.error = error
        self.refreshes = 0
        #: What a kept snapshot holds, with the proofs that came after it was read.
        self.kept: dict[str, Any] = {}
        #: What a read of the engine's catalog adds.
        self.stored: dict[str, Any] = {}
        self._skip_servers = {"mcp-multiplexer", "arbora"}
        self._fleet_onboarding: dict[str, Any] | None = None

    def load_catalog(self) -> dict[str, Any]:
        return self.catalog

    def admitted_connectors(self) -> frozenset[str]:
        return self.admitted()

    async def refresh_engine_catalog(self, *, fresh: bool = True) -> dict[str, Any]:
        return {True: self._read, False: self._take_kept}[fresh]()

    def _take_kept(self) -> dict[str, Any]:
        self.catalog |= self.kept
        return self.catalog

    def _read(self) -> dict[str, Any]:
        self.refreshes += 1
        if self.error is not None:
            raise self.error
        self.catalog |= self.stored
        return self.catalog


@pytest.mark.spec("ARBORA-FLEET-R041.17.6")
async def test_a_replaced_pack_of_a_served_connector_drops_the_kept_catalog() -> None:
    dropped: list[str] = []
    mux: Any = _Mux({"alpha-mcp": {}})
    mux._fleet_catalog_reader = SimpleNamespace(forget=lambda: dropped.append("old"))
    fleet = ["alpha-mcp", "beta-mcp"]
    serving = serving_catalog.ServingCatalog(mux, fleet, lambda: False)
    report = OnboardingReport(changed={"beta-mcp"})
    serving.follow(report)  # nobody was served the first pack of a connector before
    assert dropped == []
    report.changed.add("alpha-mcp")
    serving.follow(report)
    serving.follow(report)
    assert dropped == ["old"]


def test_refresh_runs_only_when_a_new_fleet_server_is_admissible() -> None:
    report = OnboardingReport(renewed=["arbora", "alpha-mcp"], onboarded=[])
    mux = _Mux({"alpha-mcp": {}})

    assert asyncio.run(refresh_serving_catalog(mux, report, ["alpha-mcp"])) is False
    report.onboarded.append("beta-mcp")
    assert (
        asyncio.run(refresh_serving_catalog(mux, report, ["alpha-mcp", "beta-mcp"]))
        is True
    )
    assert mux.refreshes == 1


@pytest.mark.spec("ARBORA-FLEET-R041.17.7")
@pytest.mark.parametrize(("replaced", "refreshes"), [((), 0), (("alpha-mcp",), 1)])
async def test_the_engine_is_not_read_again_for_unchanged_packs(
    replaced: tuple[str, ...], refreshes: int
) -> None:
    mux = _Mux({})
    report = OnboardingReport(renewed=["alpha-mcp"])
    mux.kept["alpha-mcp"] = {}
    fleet = ["alpha-mcp"]
    assert await refresh_serving_catalog(mux, report, fleet, replaced) is True
    assert mux.refreshes == refreshes


def test_refused_refresh_keeps_serving_the_prior_catalog() -> None:
    mux = _Mux({}, error=RuntimeError("children already started"))
    report = OnboardingReport(onboarded=["alpha-mcp"])

    assert asyncio.run(refresh_serving_catalog(mux, report, ["alpha-mcp"])) is False
    assert mux.refreshes == 1


def test_service_pass_publishes_its_report_to_multiplexer_status(
    eg: _Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        _onboarding_service, "configured_fleet_endpoints", lambda **_kwargs: (ALPHA,)
    )
    mux = _Mux({})
    mux.stored["alpha-mcp"] = {}
    onboarding = _onboarding(eg)
    service = FleetOnboardingService(onboarding=onboarding, multiplexer=mux)

    report = _run_in_session(service.run_pass())

    assert report.onboarded == ["alpha-mcp"]
    assert mux.refreshes == 1
    assert mux._fleet_onboarding == report.as_dict()
    deployed = onboarding.declarations.deployed_pack("alpha-mcp")
    assert getattr(deployed, "pack_digest", "") == "6" * 64


@pytest.mark.spec("ARBORA-FLEET-R041.23")
def test_a_registered_connector_is_onboarded_until_the_engine_holds_it(
    eg: _Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        _onboarding_service, "configured_fleet_endpoints", lambda **_kwargs: (ALPHA,)
    )
    mux = _Mux({"alpha-mcp": {}})  # the registry mounted it
    mux.admitted = lambda: frozenset()  # the engine does not hold it
    no_wait = partial(PackShowing, wait_s=0)
    monkeypatch.setattr(serving_catalog, "PackShowing", no_wait)
    service = FleetOnboardingService(onboarding=_onboarding(eg), multiplexer=mux)
    assert _run_in_session(service.run_pass()).onboarded == ["alpha-mcp"]
    assert mux.refreshes == 1
    mux.admitted = lambda: frozenset({"alpha-mcp"})
    assert _run_in_session(service.run_pass()).onboarded == []
    assert mux.refreshes == 1


@pytest.mark.spec("ARBORA-FLEET-R041.28")
def test_a_pack_of_the_last_start_is_compared_before_it_counts_as_admitted(
    eg: _Registry, monkeypatch: pytest.MonkeyPatch
) -> None:

    monkeypatch.setattr(
        _onboarding_service, "configured_fleet_endpoints", lambda **_kwargs: (ALPHA,)
    )
    digest = asyncio.run(_head_digest(ALPHA, _HEAD_CATALOG))
    eg.leases["alpha-mcp"] = _FAR_FUTURE_LEASE_MS
    eg.heads["alpha-mcp"] = (_HEAD_CATALOG, digest)
    mux = _Mux({"alpha-mcp": {}})  # the engine's catalog holds it since the last start
    onboarding = _onboarding(eg)
    mux.fleet = FleetState(declarations=onboarding.declarations)
    monkeypatch.setattr(
        _onboarding_service, "registered_fleet_endpoints", lambda **_kwargs: (ALPHA,)
    )
    unconfirmed = _onboarding_service.unconfirmed_connectors
    assert unconfirmed(mux) == {"alpha-mcp"}
    service = FleetOnboardingService(onboarding=onboarding, multiplexer=mux)
    report = _run_in_session(service.run_pass())
    assert "alpha-mcp" in report.renewed and report.onboarded == []
    assert unconfirmed(mux) == frozenset() and eg.attested == []


@pytest.mark.spec("ARBORA-FLEET-R028")
def test_service_runs_once_then_per_interval_until_stopped(eg: _Registry) -> None:
    stop = threading.Event()
    service = FleetOnboardingService(
        onboarding=_onboarding(eg), multiplexer=_Mux({}), interval_s=0, stop=stop
    )
    passes = service.passes()

    next(passes)
    next(passes)
    stop.set()
    assert next(passes, "stopped") == "stopped"


def test_a_failing_pass_never_escapes_the_boot_thread(
    eg: _Registry, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(**_kwargs: Any) -> Any:
        raise ValueError("MCP catalog must be an object")

    monkeypatch.setattr(_onboarding_service, "configured_fleet_endpoints", broken)
    service = FleetOnboardingService(onboarding=_onboarding(eg), multiplexer=_Mux({}))

    service._run_pass_safely()

    assert eg.registers == []


def test_boot_without_an_engine_starts_no_thread() -> None:
    started = start_fleet_onboarding(
        gateway=GatewayState(),
        engine=SimpleNamespace(),
        session=_session(),
        multiplexer=_Mux({}),
        virtual_catalog=VirtualCatalog(),
        declarations=Declarations(),
        action_policies=ActionPolicies(),
    )

    assert started is None


@pytest.mark.spec("ARBORA-FLEET-R002.5")
def test_bootstrap_passes_the_process_virtual_catalog_to_onboarding(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    catalog = VirtualCatalog()
    seen: list[object] = []

    def start(self: FleetOnboardingService) -> object:
        seen.append(self.onboarding.virtual_catalog)
        return object()

    monkeypatch.setattr(FleetOnboardingService, "start", start)
    started = start_fleet_onboarding(
        gateway=GatewayState(),
        engine=SimpleNamespace(graph_compute=object()),
        session=_session(),
        multiplexer=_Mux({}),
        virtual_catalog=catalog,
        declarations=Declarations(),
        action_policies=ActionPolicies(),
    )

    assert started is not None
    assert seen == [catalog]
    assert catalog.scope == (TENANT, GRAPH)


@pytest.mark.spec("ARBORA-FLEET-R041.20.1")
def test_service_wires_the_authority_renew_hook_into_the_pass(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The warm-up pass renews the host authority hook it was handed."""

    import asyncio
    import time
    from types import SimpleNamespace

    from arbora.security.actor_context import CredentialLease
    from arbora.security.process_authority import LeaseRenewalAuthority

    seen: list[Any] = []
    renewed: list[str] = []

    def start(self: FleetOnboardingService) -> object:
        seen.append(self.onboarding.authority)
        return object()

    now = time.time()
    lease = CredentialLease(int(now) + 200, issued_at=now - 200)
    hook = LeaseRenewalAuthority(
        SimpleNamespace(actor=SimpleNamespace(credential_lease=lease)),
        lambda: renewed.append("renewed"),
    )
    monkeypatch.setattr(FleetOnboardingService, "start", start)
    started = start_fleet_onboarding(
        gateway=GatewayState(),
        engine=SimpleNamespace(graph_compute=object()),
        session=_session(),
        multiplexer=_Mux({}),
        virtual_catalog=VirtualCatalog(),
        declarations=Declarations(),
        action_policies=ActionPolicies(),
        renew_authority=hook,
    )

    assert started is not None
    assert seen == [hook]
    assert hook.near_expiry() is True
    asyncio.run(hook.renew())
    assert renewed == ["renewed"]


@pytest.mark.spec("ARBORA-OPS-R918.34")
def test_a_command_reads_the_records_of_the_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Else its action rules count as unreadable and it holds its own work."""
    from arbora.mcp_server import bootstrap, runtime
    from arbora.mcp_server.served_engine import EngineHandles

    session = _session()
    monkeypatch.setattr(runtime, "_mint_process_session", lambda _t, _k, _c: session)
    monkeypatch.setattr(bootstrap, "_wait_for_engine_materialization", lambda e: None)
    monkeypatch.setattr(EngineHandles, "served", lambda self: self)
    with production_ops_cli.ProcessHost().open() as (_opened, handles):
        assert handles._door_session() is session


def test_cli_runs_one_full_pass_and_fails_on_any_server(
    eg: _Registry,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from arbora.mcp_server import bootstrap, runtime
    from arbora.mcp_server.served_engine import EngineHandles

    async def capture(
        endpoint: FleetEndpoint, *, auth: Any = None, **_release: Any
    ) -> Any:
        if endpoint is BETA:
            raise ConnectionError(f"{endpoint.url} refused the session")
        return await _served_pack(endpoint, auth=auth)

    monkeypatch.setattr(runtime, "_mint_process_session", lambda _t, _k, _c: _session())
    monkeypatch.setattr(EngineHandles, "served", lambda _self: eg)
    monkeypatch.setattr(
        production_ops_cli.ProcessHost,
        "action_policies",
        lambda _self, _session, _engine: ActionPolicies(),
    )
    monkeypatch.setattr(bootstrap, "_wait_for_engine_materialization", lambda e: None)
    monkeypatch.setattr(
        _onboarding_capture,
        "configured_fleet_endpoints",
        lambda **_kwargs: (ALPHA, BETA),
    )
    monkeypatch.setattr(_onboarding_module, "capture_server_pack", capture)

    code = production_ops_cli.main(["onboard-fleet", "--served-url", SELF_URL])

    report = json.loads(capsys.readouterr().out)
    assert code == 1
    assert report["operation"] == "onboard-fleet" and report["ok"] is False
    assert report["onboarded"] == ["alpha-mcp"]
    # Failure detail can carry an endpoint; the CLI prints only its type.
    assert report["failed"] == {"beta-mcp": "ConnectionError"}


@pytest.mark.spec("ARBORA-FLEET-R041.17.5")
def test_a_group_of_proven_configured_connectors_asks_nobody(monkeypatch) -> None:
    from arbora.access import shipped_publications
    from arbora.security.session import use_session
    from tests.access.test_action_policy_group import _Engine

    monkeypatch.setattr(
        shipped_publications, "_configured", lambda name: name != "added-later"
    )
    onboarding = _onboarding(_Engine())  # type: ignore[arg-type]
    names = ["one", "two", "added-later"]
    with use_session(onboarding.session):
        verdicts = onboarding.decide_imports(names)
    requests = {name: _import_request(onboarding.session, name) for name in names}
    allowed = {
        name: verdicts.take(request).allowed for name, request in requests.items()
    }
    assert allowed == {"one": True, "two": True, "added-later": False}
    # The mark ends with the group.
    assert not shipped_publications.is_configured_import("connector_pack_import", "one")
