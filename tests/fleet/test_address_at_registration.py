"""The read of a new connector goes only to an address that was judged (R101.57)."""

from __future__ import annotations

import json
import socket
import traceback
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from arbora.core import transport
from arbora.core.settings import RuntimeConfig
from arbora.fleet import listener_key
from arbora.fleet.onboarding_capture import (
    FleetEndpoint,
    capture_server_pack,
    fleet_endpoints,
    open_release_session,
)
from arbora.fleet.reachable_address import AddressRefused
from tests.fleet.test_reachable_address import _lead, _Login
from tests.fleet.test_reachable_address import connector as connector

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.57")
_HOSTS = ["127.0.0.1", "127.1", "notes.example"]


def _login(*named: str) -> Any:
    config = RuntimeConfig()
    config.mcp_http_allowed_private_hosts = list(named)
    return listener_key.ListenerKeyAuth(_Login(), config)


async def _proven(endpoint: FleetEndpoint, auth: Any) -> None:
    async with open_release_session(endpoint, auth=auth) as session:
        await session.list_tools()


async def _captured(endpoint: FleetEndpoint, auth: Any) -> None:
    await capture_server_pack(endpoint, auth=auth)


_READS = [_proven, _captured]


@pytest.mark.parametrize("read", _READS)
@pytest.mark.parametrize("scheme", ["http", "https"])
@pytest.mark.parametrize("host", _HOSTS)
async def test_the_read_sends_nothing_to_a_private_address(
    connector: Any,
    monkeypatch: pytest.MonkeyPatch,
    read: Callable[..., Any],
    scheme: str,
    host: str,
) -> None:
    _lead(monkeypatch, "notes.example")
    url = connector[0].replace("http://127.0.0.1", f"{scheme}://{host}")
    with pytest.raises(AddressRefused):
        await read(FleetEndpoint("notes", url), _login())
    assert connector[1].requests == []


@pytest.mark.parametrize("read", _READS)
async def test_a_name_that_turns_inside_after_the_check_gets_no_login(
    connector: Any, monkeypatch: pytest.MonkeyPatch, read: Callable[..., Any]
) -> None:
    """The name is judged as public and leads to this machine at the connection."""
    asked, answers = socket.getaddrinfo, iter(["93.184.215.14"])
    led: list[str] = []

    def look_up(host: Any, *more: Any, **named: Any) -> Any:
        if host not in ("notes.example", b"notes.example"):
            return asked(host, *more, **named)
        led.append(next(answers, "127.0.0.1"))
        return asked(led[-1], *more, **named)

    monkeypatch.setattr(socket, "getaddrinfo", look_up)
    url = connector[0].replace("http://127.0.0.1", "https://notes.example")
    with pytest.raises(Exception) as failed:  # noqa: B017 - the library wraps it
        await read(FleetEndpoint("notes", url), _login())
    whole = "".join(traceback.format_exception(failed.value))
    assert "PinnedEgressViolation" in whole
    assert led[:2] == ["93.184.215.14", "127.0.0.1"]
    assert connector[1].requests == []


@pytest.mark.parametrize("read", _READS)
async def test_a_redirect_leads_to_no_other_host(
    connector: Any, monkeypatch: pytest.MonkeyPatch, read: Callable[..., Any]
) -> None:
    """The public server sends the read, with its login, to an address inside."""
    seen: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(307, headers={"location": connector[0]})

    real = transport.create_async_http_client
    monkeypatch.setattr(
        transport,
        "create_async_http_client",
        lambda **given: real(**given, transport=httpx.MockTransport(answer)),
    )
    _lead(monkeypatch, "notes.example", "93.184.215.14")
    with pytest.raises(Exception):  # noqa: B017 - the library wraps it in its own
        await read(FleetEndpoint("notes", "https://notes.example/mcp"), _login())
    assert seen and set(seen) == {"93.184.215.14"}
    assert connector[1].requests == []


@pytest.mark.parametrize("by", ["setting", "entry"])
async def test_a_host_that_the_operator_named_is_read(connector: Any, by: str) -> None:
    named = {"setting": ("127.0.0.1",), "entry": ()}[by]
    hosts = {"setting": [], "entry": ["127.0.0.1"]}[by]
    entry = {"url": connector[0], "allowed_private_hosts": hosts}
    (endpoint,) = fleet_endpoints(json.dumps({"mcpServers": {"notes": entry}}).encode())
    await _proven(endpoint, _login(*named))
    assert connector[1].requests
