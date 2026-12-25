"""The servers of a client configuration are judged like arbora's own (R101.49)."""

from __future__ import annotations

import contextlib
import json
import sys
import traceback
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from arbora.core.settings import RuntimeConfig
from arbora.core.transport import create_async_http_client, create_http_client
from arbora.fleet import client_config, client_toolsets
from arbora.fleet.client_toolsets import (
    build_url_toolset,
    open_tool_client,
    remote_toolset_provider,
)
from arbora.fleet.external_transport import checked_client_factory
from arbora.fleet.reachable_address import AddressRefused
from arbora.fleet.server_registry import install_registry_view
from tests.fleet.external_support import (
    SpyApp,
    mcp_app,
    redirect_app,
    serve,
    tool_server,
)

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.49")

STDIO = """
from fastmcp import FastMCP
server = FastMCP("local")
@server.tool
def echo(text: str) -> str:
    return f"local:{text}"
server.run(show_banner=False)
"""


@pytest.fixture(autouse=True)
def nothing_registered() -> Iterator[None]:
    install_registry_view(None)
    yield
    install_registry_view(None)


@pytest.fixture
def server() -> Iterator[tuple[str, SpyApp]]:
    app = mcp_app(tool_server())
    with serve(app) as base:
        yield f"{base}/mcp", app


def _naming(*hosts: str) -> RuntimeConfig:
    config = RuntimeConfig()
    config.mcp_http_allowed_private_hosts = list(hosts)
    return config


NAMED = ("127.0.0.1",)


async def _file(entry: dict[str, Any], config: RuntimeConfig, folder: Path) -> None:
    path = folder / "servers.json"
    path.write_text(json.dumps({"mcpServers": {"notes": entry}}))
    (toolset,) = remote_toolset_provider(config).load_config_toolsets(path)
    async with toolset:
        pass


async def _mapping(entry: dict[str, Any], config: RuntimeConfig, _: Path) -> None:
    async with open_tool_client({"mcpServers": {"notes": entry}}, config=config):
        pass


async def _two(entry: dict[str, Any], config: RuntimeConfig, _: Path) -> None:
    both = {"mcpServers": {"notes": entry, "more": entry}}
    async with open_tool_client(both, config=config) as client:
        await client.list_tools()


@pytest.fixture
def admitted(monkeypatch: pytest.MonkeyPatch) -> None:
    """The release gate has its own tests; here it lets every connection pass."""

    async def _pass(*_args: Any) -> None:
        return None

    monkeypatch.setattr(client_toolsets, "_admit_launched", _pass)


WAYS = [_file, _mapping, _two]


@pytest.mark.parametrize("way", WAYS)
async def test_an_unnamed_private_server_gets_no_request(
    way: Any, server: tuple[str, SpyApp], admitted: None, tmp_path: Path
) -> None:
    url, app = server
    with pytest.raises(Exception) as refused:
        await way({"url": url}, RuntimeConfig(), tmp_path)
    told = "".join(traceback.format_exception(refused.value))
    assert any(text in told for text in ("ADDRESS_NOT_ALLOWED", "is not permitted"))
    assert app.requests == []


@pytest.mark.parametrize("way", WAYS)
async def test_a_named_server_is_reached_with_its_own_headers(
    way: Any, server: tuple[str, SpyApp], admitted: None, tmp_path: Path
) -> None:
    url, app = server
    await way({"url": url, "headers": {"X-Notes": "one"}}, _naming(*NAMED), tmp_path)
    assert {seen.get("x-notes") for seen in app.requests} == {"one"}
    assert any("arbora/" in seen["user-agent"] for seen in app.requests)


@pytest.mark.parametrize("way", WAYS)
async def test_a_second_port_never_sees_the_header(
    way: Any, server: tuple[str, SpyApp], admitted: None, tmp_path: Path
) -> None:
    url, other = server
    first = redirect_app(url)
    with serve(first) as base:
        entry = {"url": f"{base}/mcp", "headers": {"X-Notes": "one"}}
        with contextlib.suppress(Exception):
            await way(entry, _naming(*NAMED), tmp_path)
    assert first.requests
    assert other.requests == []


async def test_a_toolset_of_a_url_follows_no_redirect(
    server: tuple[str, SpyApp],
) -> None:
    url, other = server
    first = redirect_app(url)
    with serve(first) as base, contextlib.suppress(Exception):
        async with build_url_toolset(f"{base}/mcp", config=_naming(*NAMED)):
            pass
    assert first.requests
    assert other.requests == []


def _of_a_toolset(hosts: tuple[str, ...]) -> Any:
    trust = SimpleNamespace(httpx_kwargs=lambda: {"verify": True})
    return client_toolsets._http_client_factory(trust, 5.0, hosts)


@pytest.mark.parametrize("factory", [_of_a_toolset, checked_client_factory])
async def test_nobody_can_ask_the_client_to_follow_a_redirect(
    factory: Any, server: tuple[str, SpyApp]
) -> None:
    url, other = server
    first = redirect_app(url)
    asked = {"headers": {"X-Notes": "one"}, "follow_redirects": True}
    with serve(first) as base:
        async with factory(NAMED)(**asked) as client:
            assert (await client.get(f"{base}/mcp")).status_code == 307
    assert first.requests[0]["x-notes"] == "one"
    assert other.requests == []


def test_each_call_to_a_server_of_the_file_asks_first(tmp_path: Path) -> None:
    path = tmp_path / "servers.json"
    path.write_text('{"mcpServers": {"notes": {"command": "never"}}}')
    toolsets: list[Any] = []
    for loaded in remote_toolset_provider(_naming()).load_config_toolsets(path):
        loaded.apply(toolsets.append)
    asks = client_toolsets._asked_call
    assert [toolset.process_tool_call for toolset in toolsets] == [asks]


async def test_a_fixed_token_still_signs_in_and_no_other_kind_does(
    server: tuple[str, SpyApp], admitted: None, tmp_path: Path
) -> None:
    url, app = server
    await _mapping({"url": url, "auth": "one-token"}, _naming(*NAMED), tmp_path)
    assert {seen.get("authorization") for seen in app.requests} == {"Bearer one-token"}
    with pytest.raises(ValueError, match="with a fixed token only"):
        await _mapping({"url": url, "auth": "oauth"}, _naming(*NAMED), tmp_path)


async def test_the_transforms_of_a_server_stay(
    server: tuple[str, SpyApp], admitted: None
) -> None:
    url, app = server
    entry = {"url": url, "tools": {"echo": {"name": "say"}}}
    target = {"mcpServers": {"notes": entry}}
    async with open_tool_client(target, config=_naming(*NAMED)) as client:
        assert [tool.name for tool in await client.list_tools()] == ["say"]
    app.requests.clear()
    with pytest.raises(AddressRefused):
        async with open_tool_client(target, config=RuntimeConfig()):
            pass
    assert app.requests == []


@pytest.mark.parametrize("way", [_file, _mapping])
async def test_a_server_that_arbora_launches_needs_no_address(
    way: Any, admitted: None, tmp_path: Path
) -> None:
    await way({"command": sys.executable, "args": ["-c", STDIO]}, _naming(), tmp_path)


async def _url(entry: dict[str, Any], config: RuntimeConfig, _: Path) -> None:
    async with build_url_toolset(entry["url"], config=config):
        pass


@pytest.mark.parametrize("way", [_url, _file])
async def test_a_proxy_in_the_profile_is_refused_by_name(
    way: Any,
    server: tuple[str, SpyApp],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    secret = "http://ann:secret@proxy.example:3128"
    trust = SimpleNamespace(
        httpx_kwargs=lambda: {"verify": True, "proxy": secret}, cleanup=lambda: None
    )
    monkeypatch.setattr(
        "arbora.core.transport.resolve_configured_tls_profile", lambda *_a, **_k: trust
    )
    with pytest.raises(ValueError, match="PROXY_NOT_ALLOWED") as refused:
        await way({"url": server[0]}, _naming(*NAMED), tmp_path)
    assert "proxy.example" not in str(refused.value)
    assert server[1].requests == []


@pytest.mark.parametrize("create", [create_http_client, create_async_http_client])
@pytest.mark.parametrize(
    "beside", [{"proxy": "http://p.example"}, {"mounts": {"https://": None}}]
)
def test_no_client_that_judges_goes_through_a_proxy(
    create: Any, beside: dict[str, Any]
) -> None:
    with pytest.raises(ValueError, match="PROXY_NOT_ALLOWED"):
        create(pin_egress=True, **beside)
    assert isinstance(create(**beside), httpx.Client | httpx.AsyncClient)


TOKEN = "tok-very-secret"  # sanitizer:ignore - synthetic


@pytest.mark.parametrize("way", [_file, _mapping])
@pytest.mark.parametrize(
    ("entry", "place"),
    [
        ({"url": 5, "headers": {"A": TOKEN}}, "mcpServers.url"),
        ({"url": "http://bank.example/mcp", "headers": [TOKEN]}, "mcpServers.headers"),
        ({"command": 5, "env": {"A": TOKEN}}, "mcpServers.command"),
    ],
)
async def test_a_configuration_that_is_not_valid_is_not_quoted(
    way: Any, entry: dict[str, Any], place: str, tmp_path: Path
) -> None:
    with pytest.raises(ValueError, match="the client configuration is not") as refused:
        await way(entry, _naming(*NAMED), tmp_path)
    told = "".join(traceback.format_exception(refused.value))
    assert str(refused.value).endswith(f"not valid at {place}")
    assert TOKEN not in told and "bank.example" not in told


@pytest.mark.parametrize(
    "text", [TOKEN, '{"mcpServers": {"a": {"url": "${NOT_SET}"}}}']
)
def test_a_file_that_can_not_be_read_is_not_quoted(text: str, tmp_path: Path) -> None:
    path = tmp_path / "servers.json"
    path.write_text(text)
    with pytest.raises(ValueError, match="can not be read") as refused:
        remote_toolset_provider(_naming()).load_config_toolsets(path)
    assert text not in "".join(traceback.format_exception(refused.value))


@pytest.mark.parametrize("way", [_file, _mapping])
async def test_a_file_refuses_an_address_with_the_code_of_a_mapping(
    way: Any, admitted: None, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(AddressRefused):
        await way({"url": "http://10.1.2.3/mcp"}, _naming(), tmp_path)

    async def inside(_url: str, _hosts: Any) -> None:
        raise AddressRefused

    # A name that leads to a private address is known only when it is looked up.
    monkeypatch.setattr(client_config, "require_resolved", inside)
    with pytest.raises(Exception, match="ADDRESS_NOT_ALLOWED") as refused:
        await way({"url": "https://bank.example/mcp"}, _naming(), tmp_path)
    assert "bank.example" not in str(refused.value)
