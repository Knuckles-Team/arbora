"""An address that arbora may not reach is refused where a person sees it (R101.49)."""

from __future__ import annotations

import asyncio
import socket
import time
from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import pytest
from fastmcp.exceptions import ToolError
from scion_sdk.http.egress_policy import PinnedEgressViolation

from arbora.core import settings
from arbora.core.settings import RuntimeConfig
from arbora.core.transport import create_async_http_client, create_http_client
from arbora.fleet import fleet_start
from arbora.fleet.admission import Admission, admission
from arbora.fleet.reachable_address import (
    ADDRESS_NOT_ALLOWED,
    ALLOW_HOST,
    AddressRefused,
    address_fault,
    require_resolved,
)
from arbora.fleet.release_proof import fleet_faults, known_facts
from arbora.fleet.server_registry import (
    RegistryRefused,
    ServerRegistration,
    ServerRegistryView,
    install_registry_view,
    registry_view,
)
from arbora.fleet_tool_call import FleetToolCallError, call_fleet_tool
from arbora.security.actor_context import use_actor
from arbora.security.session import use_session
from tests.fleet.catalog_fixture import multiplexer_from_fixture
from tests.fleet.external_support import SpyApp, declare, mcp_app, serve, tool_server
from tests.fleet.test_audience_forwarding import ACTOR
from tests.fleet.test_connection_of_nobody import _session

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.49")

NAMED = frozenset({"127.0.0.1"})


@pytest.mark.parametrize(
    ("url", "hosts", "refused"),
    [
        ("http://127.0.0.1:8101/mcp", (), True),
        ("http://localhost:8101/mcp", (), True),
        ("http://[::1]:8101/mcp", (), True),
        ("https://127.0.0.1/mcp", (), True),
        ("https://10.1.2.3/mcp", (), True),
        ("http://169.254.169.254/latest", (), True),
        ("http://example.org/mcp", (), True),
        ("https://example.org/mcp", (), False),
        ("http://127.0.0.1:8101/mcp", NAMED, False),
        ("https://10.1.2.3/mcp", ("10.1.2.3",), False),
        ("http://10.1.2.4/mcp", ("10.1.2.3",), True),
        # Known only at the connection, or no address at all.
        ("${NOTES_URL}", (), False),
        ("", (), False),
    ],
)
def test_a_private_address_is_reachable_only_when_it_is_named(
    url: str, hosts: Any, refused: bool
) -> None:
    assert bool(address_fault(url, hosts)) is refused


@pytest.mark.parametrize(
    ("url", "leads_to", "refused"),
    [
        ("https://127.1/mcp", "", True),
        ("https://2130706433/mcp", "", True),
        ("https://notes.example/mcp", "10.0.0.7", True),
        ("https://notes.example/mcp", "169.254.169.254", True),
        ("https://notes.example/mcp", "93.184.215.14", False),
    ],
)
async def test_a_name_that_leads_to_a_private_address_is_refused(
    url: str, leads_to: str, refused: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The address is judged after the name is resolved, before anything is sent."""
    asked = socket.getaddrinfo
    monkeypatch.setattr(
        socket, "getaddrinfo", lambda host, *a, **k: asked(leads_to or host, *a, **k)
    )
    assert address_fault(url, ()) == ""  # the text alone does not show it
    expected = [nullcontext(), pytest.raises(AddressRefused)][refused]
    with expected:
        await require_resolved(url, ())
    await require_resolved(
        url, (urlsplit(url).hostname or "",)
    )  # the operator named it


@pytest.mark.parametrize("address", ["127.1", "2130706433", "notes.example"])
async def test_the_outbound_client_sends_nothing_to_a_private_address(
    connector: tuple[str, SpyApp], address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The client judges each request again, so a name that changes meanwhile helps nobody."""
    asked = socket.getaddrinfo
    leads: dict[Any, str] = {
        "notes.example": "127.0.0.1",
        b"notes.example": "127.0.0.1",
    }
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, *a, **k: asked(leads.get(host, host), *a, **k),
    )
    # A path without an open stream, so that the server ends with the test.
    url = connector[0].replace("127.0.0.1", address) + "/none"
    async with create_async_http_client(pin_egress=True) as client:
        with pytest.raises(PinnedEgressViolation):
            await client.get(url)
    with create_http_client(pin_egress=True) as blocking:
        with pytest.raises(PinnedEgressViolation):
            await asyncio.to_thread(blocking.get, url)
    assert connector[1].requests == []
    named = create_async_http_client(pin_egress=True, allowed_private_hosts=[address])
    async with named as client:
        await client.get(url)
    assert len(connector[1].requests) == 1


def _server(url: str, **more: Any) -> ServerRegistration:
    return ServerRegistration(name="notes", kind="pending", url=url, **more)


def test_the_registration_names_the_setting(registry: Any) -> None:
    with pytest.raises(RegistryRefused) as refusal:
        registry.register(_server("http://127.0.0.1:8101/mcp"), actor="op")
    assert refusal.value.code == ADDRESS_NOT_ALLOWED
    assert "MCP_HTTP_ALLOWED_PRIVATE_HOSTS" in str(refusal.value)
    assert registry.get("notes") is None
    named = _server("http://127.0.0.1:8101/mcp", allowed_private_hosts=tuple(NAMED))
    registry.register(named, actor="op")
    with pytest.raises(RegistryRefused) as moved:
        registry.update("notes", {"url": "http://10.1.2.3/mcp"}, actor="op")
    assert moved.value.code == ADDRESS_NOT_ALLOWED
    assert registry.get("notes").url == "http://127.0.0.1:8101/mcp"


@pytest.fixture
def connector() -> Iterator[tuple[str, SpyApp]]:
    app = mcp_app(tool_server())
    with serve(app) as base:
        yield f"{base}/mcp", app


@pytest.fixture
def started(
    connector: tuple[str, SpyApp], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Any]:
    """The start of arbora with a configured connector whose host nobody named."""
    path = tmp_path / "mcp_config.json"
    monkeypatch.setattr(settings, "mcp_config_path", lambda: path)
    monkeypatch.setenv("MCP_CONFIG", str(path))
    declare({"notes": {"url": connector[0], "kind": "connector"}})
    source = settings.mcp_config_path()
    mux = multiplexer_from_fixture(source, mcp_http_allowed_private_hosts=[])
    view = fleet_start.install_configured_fleet(mux)
    view.replace(())  # the engine answered, and holds no record
    mux.install_registered()
    yield mux
    install_registry_view(None)


async def test_the_start_and_the_status_say_why(
    started: Any, connector: tuple[str, SpyApp], caplog: pytest.LogCaptureFixture
) -> None:
    said = [r.getMessage() for r in caplog.get_records("setup")]
    assert [ALLOW_HOST in line for line in said if "may not reach" in line] == [True]
    assert fleet_faults()["address_refused"] == "notes"
    found = admission(known_facts("notes"))
    assert found.state is Admission.ADDRESS_REFUSED
    assert "MCP_HTTP_ALLOWED_PRIVATE_HOSTS" in found.next_step
    assert connector[1].requests == []


async def _probed(mux: Any) -> None:
    info = await mux.probe_server("notes", force=True)
    raise ToolError(str(info["error"]))


async def _mounted(mux: Any) -> None:
    with use_actor(_session("ann").actor), use_session(_session("ann")):
        await mux.delegate_server_tool(
            server_name="notes", tool_name="echo", arguments={"text": "hi"}, timeout=20
        )


async def _direct(_mux: Any) -> None:
    held = known_facts("notes")
    assert held.address == ADDRESS_NOT_ALLOWED
    view = registry_view()
    listed = view.get("notes") if view is not None else None
    assert listed is not None
    outside = ServerRegistryView()
    known = {"kind": "external", "effects": {"echo": "read"}, "desired": "enabled"}
    outside.replace((listed.model_copy(update=known),))
    install_registry_view(outside)
    await call_fleet_tool(
        read_only=False,
        tool="echo",
        server="notes",
        params={"text": "hi"},
        params_style="kwargs",
        actor=ACTOR,
        config=RuntimeConfig(),
    )


@pytest.mark.parametrize("way", [_probed, _mounted, _direct])
async def test_a_connection_is_refused_at_once_by_its_code(
    started: Any, connector: tuple[str, SpyApp], way: Any
) -> None:
    begun = time.monotonic()
    with pytest.raises((ToolError, FleetToolCallError), match=ADDRESS_NOT_ALLOWED):
        await way(started)
    assert time.monotonic() - begun < 10
    assert connector[1].requests == []
