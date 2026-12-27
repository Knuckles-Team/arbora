"""An address that arbora may not reach is refused where a person sees it (R101.49)."""

from __future__ import annotations

import asyncio
import contextlib
import socket
import traceback
from collections.abc import Iterator
from contextlib import nullcontext
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

import httpx
import pytest
from fastmcp.exceptions import ToolError
from scion_sdk.http.egress_policy import PinnedEgressViolation

from arbora import fleet_tool_call
from arbora.core import settings
from arbora.core.settings import RuntimeConfig
from arbora.core.transport import create_async_http_client, create_http_client
from arbora.fleet import fleet_start
from arbora.fleet.admission import Admission, admission
from arbora.fleet.child_machines import ChildState
from arbora.fleet.child_resilience import ChildRuntime
from arbora.fleet.client_toolsets import build_url_toolset, open_tool_client
from arbora.fleet.configured_fleet import ConfiguredView
from arbora.fleet.operator_file import Writer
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
from arbora.fleet_tool_call import (
    FleetToolCallError,
    _connector_client,
    call_fleet_tool,
)
from arbora.security.actor_context import use_actor
from arbora.security.session import use_session
from tests.fleet._support import serving_start
from tests.fleet.catalog_fixture import multiplexer_from_fixture
from tests.fleet.external_support import SpyApp, declare, mcp_app, serve, tool_server
from tests.fleet.test_audience_forwarding import ACTOR
from tests.fleet.test_connection_of_nobody import _session

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.49")

NAMED = frozenset({"127.0.0.1"})
#: One that its text refuses, and two that only the resolved address does.
WAYS = ["http://127.0.0.1", "https://127.1", "https://notes.example"]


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
        # Private only by the second check of the SDK, which has other words for it.
        ("https://100.64.0.1/mcp", "", True),
        ("https://[::ffff:100.64.0.9]/mcp", "", True),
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
    expected: list[Any] = [nullcontext(), pytest.raises(AddressRefused)]
    with expected[refused]:
        await require_resolved(url, ())
    await require_resolved(
        url, (urlsplit(url).hostname or "",)
    )  # the operator named it


def _lead(monkeypatch: pytest.MonkeyPatch, name: str, to: str = "127.0.0.1") -> None:
    """The public ``name`` leads to this machine, or to ``to``."""
    asked, leads = (socket.getaddrinfo, dict.fromkeys([name, name.encode()], to))
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, *a, **k: asked(leads.get(host, host), *a, **k),
    )


@pytest.mark.parametrize("address", ["127.1", "2130706433", "notes.example"])
async def test_the_outbound_client_sends_nothing_to_a_private_address(
    connector: tuple[str, SpyApp], address: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The client judges each request again, so a name that changes meanwhile helps nobody."""
    _lead(monkeypatch, "notes.example")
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


class _Login(httpx.Auth):
    """Sends a second token when the server refuses the first."""

    def auth_flow(self, request: httpx.Request) -> Any:
        request.headers["authorization"] = "old"
        answer = yield request
        if answer.status_code == 401:
            request.headers["authorization"] = "new"
            yield request


class _Connected:
    """The connection of an answer; the client compares its other end."""

    def __init__(self, address: str) -> None:
        self._address = address

    def get_extra_info(self, name: str) -> Any:
        return {"server_addr": (self._address, 443)}.get(name)


def _public_server(seen: list[tuple[str, ...]]) -> httpx.MockTransport:
    """It moves ``/mcp`` to ``/mcp/`` on the same host, and knows only the new token."""

    def answer(request: httpx.Request) -> httpx.Response:
        found = respond(request)
        found.extensions["network_stream"] = _Connected(request.url.host)
        return found

    def respond(request: httpx.Request) -> httpx.Response:
        login = request.headers["authorization"]
        names = (request.url.host, request.headers["host"])
        seen.append((*names, request.url.path, login, request.read().decode()))
        if login != "new":
            return httpx.Response(401)
        moved = {"/mcp": httpx.Response(307, headers={"location": "/mcp/"})}
        return moved.get(request.url.path, httpx.Response(200))

    return httpx.MockTransport(answer)


@pytest.mark.parametrize("url", ["https://notes.example/mcp"])
async def test_a_follow_up_request_reaches_the_same_public_host(
    url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A new token and a redirect build the next request from the one that was sent."""
    public = "93.184.215.14"
    _lead(monkeypatch, "notes.example", public)
    expected = [
        (public, "notes.example", "/mcp", "old", "{}"),
        (public, "notes.example", "/mcp", "new", "{}"),
        (public, "notes.example", "/mcp/", "new", "{}"),
    ]
    seen: list[tuple[str, ...]] = []
    given: dict[str, Any] = {
        "pin_egress": True,
        "auth": _Login(),
        "follow_redirects": True,
    }
    async with create_async_http_client(transport=_public_server(seen), **given) as one:
        answer = await one.post(url, content=b"{}")
    assert (answer.status_code, str(answer.url), seen) == (200, f"{url}/", expected)
    seen.clear()
    with create_http_client(transport=_public_server(seen), **given) as other:
        answer = await asyncio.to_thread(other.post, url, content=b"{}")
    assert (answer.status_code, str(answer.url), seen) == (200, f"{url}/", expected)


async def test_a_direct_call_is_judged_at_its_connection_too(
    connector: tuple[str, SpyApp], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The name may lead elsewhere by then; the check before the call is not enough."""
    _lead(monkeypatch, "notes.example")
    entry = {"url": connector[0].replace("127.0.0.1", "notes.example")}
    client = _connector_client("notes", entry, 5, (), RuntimeConfig())
    with pytest.raises(Exception) as failed:
        async with client:
            pass
    assert "PinnedEgressViolation" in "".join(traceback.format_exception(failed.value))
    assert connector[1].requests == []

    named = _connector_client("notes", entry, 5, ("notes.example",), RuntimeConfig())
    with contextlib.suppress(Exception):  # the stand-in speaks no whole protocol
        async with asyncio.timeout(5), named:
            pass
    assert connector[1].requests


#: Host names with a slip of the pen; two can not be looked up, and one can not be read.
UNUSABLE = (
    "https://notes..example/mcp",
    f"https://{'a' * 70}.example/mcp",
    "https://[bad/mcp",
)


def _server(url: str, **more: Any) -> ServerRegistration:
    return ServerRegistration(name="notes", kind="pending", url=url, **more)


@pytest.mark.parametrize("unusable", UNUSABLE)
def test_a_mistyped_address_is_refused_by_name(registry: Any, unusable: str) -> None:
    with pytest.raises(RegistryRefused, match="correct its address") as mistyped:
        registry.register(_server(unusable), actor="op")
    assert mistyped.value.code == ADDRESS_NOT_ALLOWED


def test_the_registration_names_the_setting(registry: Any) -> None:
    with pytest.raises(RegistryRefused) as refusal:
        registry.register(_server("http://127.0.0.1:8101/mcp"), actor="op")
    assert refusal.value.code == ADDRESS_NOT_ALLOWED
    assert "MCP_HTTP_ALLOWED_PRIVATE_HOSTS" in str(refusal.value)
    assert registry.get("notes") is None
    with pytest.raises(RegistryRefused) as led_inside:
        registry.register(_server("https://127.1/mcp"), actor="op")
    assert led_inside.value.code == ADDRESS_NOT_ALLOWED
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
def host() -> str:
    """How the declared address of the connector begins."""
    return "http://127.0.0.1"


@pytest.fixture
def started(
    connector: tuple[str, SpyApp],
    host: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Any]:
    """The start of arbora with a configured connector whose host nobody named."""
    path = tmp_path / "mcp_config.json"
    monkeypatch.setattr(settings, "mcp_config_path", lambda: path)
    monkeypatch.setenv("ARBORA_MCP_CONFIG_FILE", str(path))
    _lead(monkeypatch, "notes.example")
    url = connector[0].replace("http://127.0.0.1", host)
    declare({"notes": {"url": url, "kind": "connector"}})
    source = settings.mcp_config_path()
    mux = multiplexer_from_fixture(source, mcp_http_allowed_private_hosts=[])
    view = fleet_start.install_configured_fleet(mux)
    view.writer = Writer.OPERATOR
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


@pytest.mark.parametrize("host", ["https://notes.example"])
async def test_a_name_that_leads_inside_is_named_and_not_tried_again(
    started: Any,
    connector: tuple[str, SpyApp],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Only the name service is asked again; a name that leads elsewhere is tried again."""
    monkeypatch.setattr(fleet_start, "PAUSE_S", 0.01)
    monkeypatch.setattr(fleet_start, "KEY_PAUSE_S", 0.05)
    asked: list[str] = []

    async def probe(name: str, timeout: float) -> dict[str, Any]:
        asked.append(name)
        return {"error": "", "tools": []}

    monkeypatch.setattr(started, "probe_server", probe)
    start = fleet_start.FleetStart(started, serving_start(), remember=lambda: None)
    running = asyncio.create_task(start.run())
    async with asyncio.timeout(20):
        while not fleet_faults().get("address_refused"):
            await asyncio.sleep(0.01)
    await asyncio.sleep(0.3)
    assert asked == [] and connector[1].requests == []
    assert admission(known_facts("notes")).state is Admission.ADDRESS_REFUSED
    said = [r.getMessage() for r in caplog.records if "may not reach" in r.getMessage()]
    assert len(said) == 1 and "notes" in said[0] and ALLOW_HOST in said[0]

    _lead(monkeypatch, "notes.example", "93.184.215.14")
    async with asyncio.timeout(20):
        while not asked:
            await asyncio.sleep(0.01)
    assert not fleet_faults().get("address_refused")
    start.stop()
    await running


async def _until(true: Any) -> None:
    async with asyncio.timeout(20):
        while not true():
            await asyncio.sleep(0.01)


@pytest.mark.parametrize("unusable", UNUSABLE)
async def test_a_mistyped_address_ends_the_start_of_no_other_server(
    unusable: str,
    connector: tuple[str, SpyApp],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The other server answers on its third try and is served then."""
    path = tmp_path / "mcp_config.json"
    monkeypatch.setattr(settings, "mcp_config_path", lambda: path)
    monkeypatch.setenv("ARBORA_MCP_CONFIG_FILE", str(path))
    monkeypatch.setattr(fleet_start, "PAUSE_S", 0.01)
    monkeypatch.setattr(fleet_start, "KEY_PAUSE_S", 0.02)
    good = {"url": connector[0], "kind": "connector"}
    declare({"good": good, "notes": {"url": unusable}})
    mux = multiplexer_from_fixture(path, mcp_http_allowed_private_hosts=["127.0.0.1"])
    view = fleet_start.install_configured_fleet(mux)
    view.writer = Writer.OPERATOR
    view.replace(())
    mux.install_registered()
    asked: list[str] = []

    async def probe(name: str, timeout: float) -> dict[str, Any]:
        asked.append(name)
        return next(answers)()

    def broken() -> dict[str, Any]:
        raise RuntimeError("the second try fails in its own way")

    down = {"error": "down", "tools": []}
    answers = iter([lambda: down, broken, lambda: {"error": "", "tools": []}])

    monkeypatch.setattr(mux, "probe_server", probe)
    served: list[str] = []

    async def settle(name: str) -> bool:
        served.append(name)
        return True

    start = fleet_start.FleetStart(
        mux, serving_start(), settle=settle, remember=lambda: None
    )
    running = asyncio.create_task(start.run())
    try:
        await _until(lambda: served)
        await asyncio.sleep(0.1)
        assert served == ["good"] and set(asked) == {"good"}
        assert not running.done()
        assert admission(known_facts("notes")).state is Admission.ADDRESS_REFUSED
        start.stop()
        await running
    finally:
        install_registry_view(None)


async def test_a_name_that_can_not_be_judged_holds_no_other_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def refusal(name: str) -> str:
        return {"right": ""}[name]

    monkeypatch.setattr(fleet_start, "server_refusal", refusal)
    view = ConfiguredView({})
    view.leads_inside = dict.fromkeys(("broken", "right"), ("", ()))
    tried: list[str] = []
    view.try_again = tried.append
    start = fleet_start.FleetStart(None, serving_start())
    assert await start._opened(view) == ["right"] == tried


@pytest.mark.parametrize("host", ["https://notes.example"])
async def test_a_served_connector_whose_name_led_inside_comes_back(
    started: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The name leads inside for a moment while the connection is made again."""
    monkeypatch.setattr(fleet_start, "KEY_PAUSE_S", 0.02)

    async def connect(_stack: Any) -> tuple[list[object], list[object]]:
        await require_resolved("https://notes.example/mcp", ())
        return [object()], []

    async def probe(name: str, timeout: float) -> dict[str, Any]:
        return {"error": "", "tools": []}

    monkeypatch.setattr(started, "probe_server", probe)
    _lead(monkeypatch, "notes.example", "93.184.215.14")
    child = ChildRuntime(
        "notes", connect=connect, confirmations=cast(Any, None), config=RuntimeConfig()
    )
    child.restart_backoff_base = 0.01
    view: Any = registry_view()
    started.children["notes"] = child

    async def try_again() -> None:
        child.retry()

    view.try_again = lambda _name: try_again()
    start = fleet_start.FleetStart(started, serving_start(), remember=lambda: None)
    running = asyncio.create_task(start.run())
    try:
        await child.start()
        view.leads_inside.clear()
        _lead(monkeypatch, "notes.example")
        child.request_restart(reason="test")
        await _until(lambda: child.state is ChildState.FAILED)
        assert admission(known_facts("notes")).state is Admission.ADDRESS_REFUSED
        _lead(monkeypatch, "notes.example", "93.184.215.14")
        await _until(lambda: child.state is ChildState.UP)
        await _until(lambda: not view.leads_inside)
    finally:
        start.stop()
        await running
        await child.aclose()


@pytest.mark.parametrize("host", ["https://notes.example"])
async def test_a_client_of_the_harness_is_judged_at_its_connection(
    started: Any, connector: tuple[str, SpyApp]
) -> None:
    url = known_url()
    toolset = build_url_toolset(url, config=RuntimeConfig())
    with pytest.raises(Exception) as failed:
        async with toolset:
            pass
    assert "PinnedEgressViolation" in "".join(traceback.format_exception(failed.value))
    with pytest.raises(AddressRefused):
        async with open_tool_client(url, config=RuntimeConfig()):
            pass
    assert connector[1].requests == []


@pytest.mark.parametrize("kind", ["/mcp", "/sse"])
async def test_a_client_of_the_harness_reaches_a_named_host(
    started: Any, connector: tuple[str, SpyApp], kind: str
) -> None:
    config = RuntimeConfig()
    config.mcp_http_allowed_private_hosts = ["127.0.0.1"]
    url = connector[0].replace("/mcp", kind)
    with contextlib.suppress(Exception):  # the stand-in serves one of the two
        async with asyncio.timeout(20), build_url_toolset(url, config=config):
            pass
    assert connector[1].requests


def known_url() -> str:
    view = registry_view()
    found = view.get("notes") if view is not None else None
    assert found is not None
    return found.url


async def _probed(mux: Any) -> None:
    info = await mux.probe_server("notes", force=True)
    raise ToolError(str(info["error"]))


async def _mounted(mux: Any) -> None:
    with use_actor(_session("ann").actor), use_session(_session("ann")):
        await mux.delegate_server_tool(
            server_name="notes", tool_name="echo", arguments={"text": "hi"}, timeout=20
        )


async def _direct(_mux: Any) -> None:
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


@pytest.mark.parametrize("host", WAYS)
@pytest.mark.parametrize("way", [_probed, _mounted, _direct])
async def test_a_connection_is_refused_at_once_by_its_code(
    started: Any, connector: tuple[str, SpyApp], way: Any
) -> None:
    # A connection that waits for its time limit says something else.
    with pytest.raises((ToolError, FleetToolCallError), match=ADDRESS_NOT_ALLOWED):
        await way(started)
    assert connector[1].requests == []


@pytest.mark.parametrize("host", WAYS)
async def test_a_direct_connector_call_is_refused_by_the_same_code(
    started: Any, connector: tuple[str, SpyApp], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The entry of the server counts, also when the caller names only the server."""
    monkeypatch.setattr(fleet_tool_call, "_require_unattended", lambda *_known: None)
    with pytest.raises(FleetToolCallError, match=ADDRESS_NOT_ALLOWED):
        await _call_directly()
    assert connector[1].requests == []


async def _call_directly() -> None:
    await call_fleet_tool(
        read_only=True,
        tool="echo",
        server="notes",
        params={"text": "hi"},
        params_style="kwargs",
        actor=ACTOR,
        config=RuntimeConfig(),
    )
