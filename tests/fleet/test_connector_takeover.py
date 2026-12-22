"""A connector without a release record is served for a limited time (ARBORA-FLEET-R101.19)."""

from __future__ import annotations

import contextlib
import ipaddress
import time
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import httpx
import httpx2
import pytest
from fastmcp import Client
from scion_sdk.runner.errors import ReleaseVerificationError

from arbora.core.settings import RuntimeConfig
from arbora.fleet import (
    connector_takeover,
    pinned_connection,
    release_gate,
    takeover_service,
)
from arbora.fleet.catalog_sources import CombinedFleetSource
from arbora.fleet.client_toolsets import connector_transport, open_tool_client
from arbora.fleet.connector_takeover import (
    TAKEOVER_SECONDS,
    reads_only,
    takeover_state,
)
from arbora.fleet.multiplexer import MCPMultiplexer
from arbora.fleet.onboarding import OnboardingReport
from arbora.fleet.onboarding_service import FleetOnboardingService
from arbora.fleet.pinned_connection import AddressRefused, checked_address
from arbora.fleet.release_gate import ReleaseNotRecorded, admit_connection
from arbora.fleet.server_admin import ServerAdmin, install_server_admin
from arbora.fleet.server_class import ServerClass, call_needs_approval, policy_for
from arbora.fleet.server_registry import RegistryRefused, ServerRegistry, registry_view
from arbora.fleet.server_report import class_row
from arbora.fleet.state import FleetState
from arbora.fleet.takeover_service import (
    decide_takeovers,
    taken_over_names,
    takeover_rows,
)
from arbora.fleet_tool_call import FleetToolCallError, call_fleet_tool
from tests.fleet.external_support import mcp_app, redirect_app, serve, tool_server

OLD, NEW = "old-mcp", "new-mcp"
URL = "http://127.0.0.1:9/mcp"
FILE = {
    OLD: {"url": URL, "package": "old-agent"},
    NEW: {"url": "http://127.0.0.1:10/mcp", "package": "new-agent"},
    "stranger": {"url": "http://127.0.0.1:11/mcp"},
}
MANIFEST = {OLD: "old-agent", NEW: "new-agent"}


def _session(version: str = "1.0") -> Any:
    return SimpleNamespace(server_info=SimpleNamespace(name="old", version=version))


@pytest.fixture(autouse=True)
def loopback_is_a_test_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """The test servers listen on loopback, which no deployment may use."""
    networks = (*pinned_connection._PRIVATE, ipaddress.ip_network("127.0.0.0/8"))
    monkeypatch.setattr(pinned_connection, "_PRIVATE", networks)
    connector_takeover._lookups.clear()


@pytest.fixture
def fleet(registry: ServerRegistry) -> Iterator[ServerRegistry]:
    """A registry after the first start of an upgrade: the engine held one old pack."""
    install_server_admin(_admin(registry))
    _start(registry, FILE)
    yield registry
    install_server_admin(None)


def _admin(registry: ServerRegistry) -> ServerAdmin:
    admin = ServerAdmin(registry, _Mux(), SimpleNamespace(actor=None))

    async def direct(fn: Any, *args: Any, **kwargs: Any) -> Any:
        return fn(*args, **kwargs)

    admin._write = direct  # type: ignore[method-assign]
    return admin


class _Mux:
    fleet = SimpleNamespace(config=RuntimeConfig())

    async def apply_registration(self, _name: str, _config: Any) -> bool:
        return True


def _start(
    registry: ServerRegistry, entries: dict[str, Any], held: tuple[str, ...] = (OLD,)
) -> None:
    """What each start does: seed, settle, decide."""
    registry.seed(entries, connectors=frozenset(), packages=MANIFEST)
    view = registry_view()
    assert view is not None
    registry.settle_takeovers(entries, MANIFEST)
    decide_takeovers(registry, view, lambda names: frozenset(held) & set(names))


def _gate(monkeypatch: pytest.MonkeyPatch, refusal: Exception | None) -> None:
    async def admit(_session: Any, _label: str, **_kwargs: Any) -> dict[str, Any]:
        if refusal is not None:
            raise refusal
        return {"verified": True}

    monkeypatch.setattr(release_gate, "admit_release", admit)


def _no_record() -> ReleaseVerificationError:
    return ReleaseVerificationError("RELEASE_DIGEST_UNREPORTED")


async def _connect(name: str, version: str = "1.0") -> Any:
    return await admit_connection(_session(version), name, policy_for(name))


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R101.19")
async def test_only_a_connector_with_an_old_pack_is_taken_over(
    fleet: ServerRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _gate(monkeypatch, _no_record())
    assert taken_over_names() == {OLD}
    assert (await _connect(OLD))["state"] == "taken_over"
    with pytest.raises(ReleaseVerificationError) as refused:
        await _connect(NEW)  # a connector of the manifest that the engine never held
    assert refused.value.code == "RELEASE_DIGEST_UNREPORTED"
    assert policy_for("stranger").server_class is ServerClass.PENDING


@pytest.mark.spec("ARBORA-FLEET-R101.19")
def test_the_decision_is_made_once(fleet: ServerRegistry) -> None:
    later = {**FILE, "late-mcp": {"url": URL, "package": "late-agent"}}
    _start(fleet, later, held=(OLD, NEW, "late-mcp"))
    assert taken_over_names() == {OLD}


@pytest.mark.spec("ARBORA-FLEET-R101.19")
def test_a_fault_or_an_empty_registry_decides_nothing(registry: ServerRegistry) -> None:
    view = registry_view()
    assert view is not None

    def held(names: tuple[str, ...]) -> frozenset[str]:
        return frozenset(names)

    decide_takeovers(registry, view, held)
    registry.seed(FILE, connectors=frozenset(), packages=MANIFEST)
    view.faults["manifest"] = "unreadable"
    decide_takeovers(registry, view, held)
    assert taken_over_names() == frozenset()
    view.faults.clear()
    decide_takeovers(registry, view, held)
    assert taken_over_names() == {OLD, NEW}


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R101.19")
@pytest.mark.parametrize(
    "refusal",
    [
        ReleaseVerificationError("RELEASE_DIGEST_MISMATCH"),
        ReleaseVerificationError("RELEASE_EVIDENCE_INVALID"),
        ReleaseNotRecorded.because("RELEASE_DIGEST_MISMATCH"),
        ReleaseNotRecorded.because("RELEASE_INDEX_UNAVAILABLE"),
    ],
)
async def test_a_wrong_record_is_refused(
    fleet: ServerRegistry,
    monkeypatch: pytest.MonkeyPatch,
    refusal: ReleaseVerificationError,
) -> None:
    _gate(monkeypatch, refusal)
    with pytest.raises(ReleaseVerificationError) as refused:
        await _connect(OLD)
    assert refused.value is refusal


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R101.19")
async def test_a_release_without_a_source_commit_is_tolerated(
    fleet: ServerRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _gate(monkeypatch, ReleaseNotRecorded.because("RELEASE_SOURCE_UNKNOWN"))
    assert (await _connect(OLD))["state"] == "taken_over"


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R101.19")
async def test_a_proven_connector_cannot_fall_back(
    fleet: ServerRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _gate(monkeypatch, None)
    await _connect(OLD)
    assert fleet.get(OLD).proven and taken_over_names() == frozenset()
    _start(fleet, FILE)  # the next start of arbora
    _gate(monkeypatch, _no_record())
    with pytest.raises(ReleaseVerificationError) as refused:
        await _connect(OLD)
    assert refused.value.code == "RELEASE_DIGEST_UNREPORTED"


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R101.19")
async def test_a_proof_that_cannot_be_written_is_refused(
    fleet: ServerRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _gate(monkeypatch, None)
    install_server_admin(None)
    with pytest.raises(ReleaseVerificationError) as refused:
        await _connect(OLD)
    assert refused.value.code == "RELEASE_PIN_UNAVAILABLE"


@pytest.mark.spec("ARBORA-FLEET-R101.19")
def test_a_new_address_ends_it_and_sends_no_credential(fleet: ServerRegistry) -> None:
    fleet.update(OLD, {"url": "http://127.0.0.1:12/mcp"}, actor="op")
    assert not policy_for(OLD).sends_arbora_credentials
    assert not policy_for(OLD).callable
    fleet.update(OLD, {"url": URL}, actor="op")  # the old address does not revive it
    _start(fleet, FILE)
    assert taken_over_names() == frozenset() and not policy_for(OLD).callable


@pytest.mark.spec("ARBORA-FLEET-R101.19")
@pytest.mark.parametrize(
    "changed", [{"url": "http://127.0.0.1:12/mcp"}, {"package": "other-agent"}, None]
)
def test_a_change_of_the_manifest_entry_ends_it(
    fleet: ServerRegistry, changed: dict[str, str] | None
) -> None:
    entries = {k: v for k, v in FILE.items() if k != OLD}
    if changed is not None:
        entries[OLD] = {**FILE[OLD], **changed}
    _start(fleet, entries)
    assert taken_over_names() == frozenset()
    assert not policy_for(OLD).sends_arbora_credentials


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R101.19")
async def test_another_server_version_at_the_address_ends_it(
    fleet: ServerRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _gate(monkeypatch, _no_record())
    await _connect(OLD, "1.0")
    with pytest.raises(ReleaseVerificationError):
        await _connect(OLD, "1.1")
    assert not policy_for(OLD).sends_arbora_credentials


def _resolver(monkeypatch: pytest.MonkeyPatch, *answers: str) -> list[str]:
    """Answer each lookup with the next address; the last one stays."""
    asked: list[str] = []

    def lookup(host: str, *_args: Any, **_kwargs: Any) -> list[Any]:
        asked.append(host)
        chosen = answers[min(len(asked), len(answers)) - 1]
        return [(2, 1, 6, "", (address, 0)) for address in chosen.split()]

    monkeypatch.setattr(pinned_connection.socket, "getaddrinfo", lookup)
    return asked


@pytest.mark.spec("ARBORA-FLEET-R101.20")
@pytest.mark.parametrize(
    "addresses",
    [
        "93.184.216.34",
        "10.0.0.5 93.184.216.34",
        "127.0.0.1",
        "::1",
        "169.254.169.254",
        "fe80::1",
        "fd00:ec2::254",
        "::ffff:169.254.169.254",
        "0.0.0.0",
    ],
)
def test_an_address_that_is_not_private_gets_nothing(
    fleet: ServerRegistry, monkeypatch: pytest.MonkeyPatch, addresses: str
) -> None:
    monkeypatch.setattr(pinned_connection, "_PRIVATE", pinned_connection._PRIVATE[:-1])
    _resolver(monkeypatch, addresses)
    with pytest.raises(AddressRefused):
        checked_address("old.example")
    connector_takeover._lookups.clear()
    assert not policy_for(OLD).sends_arbora_credentials and not policy_for(OLD).callable


@pytest.mark.spec("ARBORA-FLEET-R101.20")
def test_the_operator_narrows_the_networks(monkeypatch: pytest.MonkeyPatch) -> None:
    _resolver(monkeypatch, "10.1.0.5")
    assert checked_address("old.example") == "10.1.0.5"
    monkeypatch.setenv("ARBORA_FLEET_TAKEOVER_NETWORKS", "10.1.0.0/16, 10.2.0.0/16")
    assert checked_address("old.example") == "10.1.0.5"
    for narrower in ("10.2.0.0/16", "93.184.216.0/24", "no network"):
        monkeypatch.setenv("ARBORA_FLEET_TAKEOVER_NETWORKS", narrower)
        with pytest.raises(AddressRefused):
            checked_address("old.example")


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R101.20")
@pytest.mark.parametrize("library", [httpx, httpx2])
async def test_a_request_goes_to_the_checked_address(
    monkeypatch: pytest.MonkeyPatch, library: Any
) -> None:
    sent: list[Any] = []

    class Inner(library.AsyncBaseTransport):  # type: ignore[misc]
        async def handle_async_request(self, request: Any) -> Any:
            sent.append(request)
            return library.Response(200)

    asked = _resolver(monkeypatch, "10.0.0.5", "93.184.216.34")
    transport = pinned_connection.pinned_transport(library, Inner())
    async with library.AsyncClient(transport=transport) as client:
        await client.get("https://old.example:8443/mcp")
        assert asked == ["old.example"]
        with pytest.raises(AddressRefused):
            await client.get("https://old.example:8443/mcp")
    (request,) = sent  # the second lookup gave a public address: nothing was sent
    assert str(request.url) == "https://10.0.0.5:8443/mcp"
    assert request.headers["host"] == "old.example:8443"
    assert request.extensions["sni_hostname"] == "old.example"


def _lapse(monkeypatch: pytest.MonkeyPatch, days: float) -> None:
    later = time.time() + days * 86_400
    monkeypatch.setattr("arbora.fleet.connector_takeover.time.time", lambda: later)


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R101.19")
async def test_it_expires_and_is_prolonged_once(
    fleet: ServerRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    _gate(monkeypatch, _no_record())
    _lapse(monkeypatch, 14.1)
    assert policy_for(OLD).server_class is ServerClass.PENDING
    assert not policy_for(OLD).sends_arbora_credentials
    assert takeover_rows()[0]["reason"] == "replace by a version with a release record"
    assert class_row(OLD, None)["state"] == "expired"
    admin, person = _admin(fleet), SimpleNamespace(principal="op")
    await admin.prolong(person, {"name": OLD})
    assert (await _connect(OLD))["state"] == "taken_over"
    with pytest.raises(RegistryRefused) as again:
        await admin.prolong(person, {"name": OLD})
    assert again.value.code == "TAKEOVER_PROLONGED_ONCE"
    with pytest.raises(RegistryRefused) as other:
        await admin.prolong(person, {"name": NEW})
    assert other.value.code == "NOT_TAKEN_OVER"
    assert takeover_state(fleet.get(OLD), time.time() + 3 * TAKEOVER_SECONDS) == (
        "expired"
    )


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R101.20")
async def test_after_the_end_only_a_check_of_a_person_carries_the_credential(
    registry: ServerRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    class Bearer(httpx2.Auth):
        def auth_flow(self, request: Any) -> Any:
            request.headers["Authorization"] = "Bearer sentinel"
            yield request

    monkeypatch.setattr(
        "arbora.fleet.onboarding_capture._child_auth", lambda _config: Bearer()
    )
    monkeypatch.setattr(
        "arbora.fleet.client_toolsets._service_auth", lambda _config: Bearer()
    )
    app = mcp_app(tool_server())
    with serve(app) as base:
        url = f"{base}/mcp"
        _start(registry, {OLD: {"url": url, "package": "old-agent"}})
        _lapse(monkeypatch, 14.1)
        with pytest.raises(ReleaseVerificationError):
            async with open_tool_client(url, config=RuntimeConfig(), timeout=5):
                pass
        with pytest.raises(FleetToolCallError):
            await call_fleet_tool(tool="echo", server=OLD, actor=SimpleNamespace())
        assert not [r for r in app.requests if "authorization" in r]
        admin, person = _admin(registry), SimpleNamespace(principal="op")
        with pytest.raises(RegistryRefused) as other:
            await admin.recheck(person, {"name": OLD, "url": f"{base}/other"})
        assert other.value.code == "REGISTRATION_CONFLICT" and not app.requests
        _gate(monkeypatch, _no_record())
        with pytest.raises(RegistryRefused) as unproven:
            await admin.recheck(person, {"name": OLD, "url": url})
        assert unproven.value.code == "RELEASE_NOT_PROVEN"
        assert [r for r in app.requests if r.get("authorization") == "Bearer sentinel"]
        assert not policy_for(OLD).sends_arbora_credentials
        _gate(monkeypatch, None)
        await admin.recheck(person, {"name": OLD, "url": url})
        assert registry.get(OLD).proven and policy_for(OLD).sends_arbora_credentials


@pytest.mark.spec("ARBORA-FLEET-R101.19")
def test_the_last_seven_days_are_a_warning(
    fleet: ServerRegistry, caplog: pytest.LogCaptureFixture
) -> None:
    now = time.time()
    assert not takeover_rows(now)[0]["ends_soon"]
    assert takeover_rows(now + 7 * 86_400 + 60)[0]["ends_soon"]
    with caplog.at_level("INFO", logger="arbora.fleet.takeover"):
        takeover_service.report_takeovers()
    assert OLD in caplog.text


@pytest.mark.spec("ARBORA-FLEET-R101.19")
@pytest.mark.parametrize("field", ["takeover", "proven", "package", "origin"])
def test_no_change_of_a_registration_sets_it(fleet: ServerRegistry, field: str) -> None:
    with pytest.raises(RegistryRefused) as refused:
        fleet.update(NEW, {field: None}, actor="op")
    assert refused.value.code == "FIELD_NOT_UPDATABLE"


# -- calls -----------------------------------------------------------------


@pytest.mark.spec("ARBORA-FLEET-R101.19")
def test_a_read_needs_the_statement_and_the_name() -> None:
    says = {"readOnlyHint": True}
    assert reads_only("old-mcp", "old_list_items", says)
    assert reads_only("old-mcp", "get_item", says)
    assert not reads_only("old-mcp", "get_item", None)
    assert not reads_only("old-mcp", "old_items", says)
    assert not reads_only("old-mcp", "get_and_delete_item", says)


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R101.19")
async def test_a_call_that_is_no_sure_read_asks(fleet: ServerRegistry) -> None:
    def tool(name: str, reads: bool) -> dict[str, Any]:
        return {
            "name": name,
            "description": "Text.",
            "inputSchema": {"type": "object"},
            "annotations": {"readOnlyHint": reads},
        }

    async def verified() -> Any:
        return SimpleNamespace(servers=())

    async def live() -> Any:
        return {OLD: {"tools": [tool("list_items", True), tool("items", True)]}}

    async def sdk() -> tuple[()]:
        return ()

    assert call_needs_approval(OLD, "list_items")  # not probed yet
    source = CombinedFleetSource(verified=verified, live=live, sdk=sdk)
    served = {i.name: i for i in await source() if i.kind == "tool"}
    assert served["list_items"].annotations == {"readOnlyHint": True}
    assert not served["items"].annotations and served["items"].details["untrusted"]
    assert not call_needs_approval(OLD, "list_items")
    assert call_needs_approval(OLD, "items")
    assert not call_needs_approval(NEW, "items")  # the release gate judges it


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R101.20")
async def test_the_credential_follows_no_redirect(registry: ServerRegistry) -> None:
    sink = mcp_app(tool_server())
    with serve(sink) as sink_base:
        hop = redirect_app(f"{sink_base}/mcp")
        with serve(hop) as hop_base:
            entry = {OLD: {"url": f"{hop_base}/mcp", "package": "old-agent"}}
            _start(registry, entry)
            assert taken_over_names() == {OLD}
            transport = connector_transport(entry[OLD]["url"], pinned=True)
            with pytest.raises(Exception):  # noqa: B017 - refused, whatever the SDK type
                async with Client(transport, auth="sentinel-token", timeout=5):
                    pass
            with pytest.raises(ReleaseVerificationError):  # no toolset for it either
                async with open_tool_client(
                    entry[OLD]["url"], config=RuntimeConfig(), timeout=5
                ):
                    pass
    assert hop.requests and sink.requests == []
    assert connector_transport("local") == "local"


# -- the pass that comes again soon ------------------------------------------


@pytest.mark.spec("ARBORA-FLEET-R041.24")
def test_a_pass_that_left_a_connector_out_runs_again_soon(
    fleet: ServerRegistry,
) -> None:
    admitted: set[str] = set()
    service = FleetOnboardingService(
        onboarding=SimpleNamespace(),  # type: ignore[arg-type]
        multiplexer=SimpleNamespace(admitted_connectors=lambda: frozenset(admitted)),
    )
    report = OnboardingReport()
    assert service._left_out(report, [OLD, NEW]) == {NEW}  # OLD is served meanwhile
    delays = []
    for service.incomplete in range(7):
        delays.append(service.next_delay())
    assert delays == [1800.0, 15.0, 60.0, 240.0, 960.0, 1800.0, 1800.0]
    admitted.add(NEW)
    assert service._left_out(report, [OLD, NEW]) == set()


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-FLEET-R101.20")
async def test_the_child_connection_is_pinned_and_marks_the_server(
    registry: ServerRegistry, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The multiplexer reaches a taken-over connector through the checked address only."""
    asked: list[str] = []

    def checked(host: str) -> str:
        asked.append(host)
        return checked_address(host)

    monkeypatch.setattr(pinned_connection, "checked_address", checked)
    _gate(monkeypatch, _no_record())
    mux = MCPMultiplexer(object(), fleet=FleetState())  # type: ignore[arg-type]
    app = mcp_app(tool_server())
    install_server_admin(_admin(registry))
    with serve(app) as base:
        entry = {"url": f"{base}/mcp", "package": "old-agent"}
        _start(registry, {OLD: entry})
        child = {"url": entry["url"], "allowed_private_hosts": ["127.0.0.1"]}
        async with contextlib.AsyncExitStack() as stack:
            session = await mux.transport._open_one_session(OLD, child, stack)
            assert (await session.list_tools()).tools
        seen = len(app.requests)
        assert seen and len(asked) == seen
        assert registry.get(OLD).takeover.served.startswith("loopback")
        monkeypatch.setattr(pinned_connection, "_PRIVATE", ())
        with pytest.raises(Exception):  # noqa: B017 - refused, whatever the SDK type
            async with contextlib.AsyncExitStack() as stack:
                await mux.transport._open_one_session(OLD, child, stack)
        assert len(app.requests) == seen
    install_server_admin(None)
