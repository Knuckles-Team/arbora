"""A registered server keeps its rules on every way that the harness opens itself."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import FastMCP
from meristem.host_ports import HostToolError
from pydantic_ai import RunContext, RunUsage
from pydantic_ai.models.test import TestModel

from arbora.core.settings import RuntimeConfig
from arbora.fleet import client_toolsets, release_proof
from arbora.fleet.child_send import ToolSwitchedOff
from arbora.fleet.client_toolsets import (
    build_url_toolset,
    load_config_toolsets,
    open_tool_client,
)
from arbora.fleet.configured_fleet import ConfiguredView, configured_registrations
from arbora.fleet.declared_addresses import same_place
from arbora.fleet.server_class import (
    ServerClassConflict,
    policy_for_launch,
    policy_for_url,
)
from arbora.fleet.server_registry import install_registry_view
from tests.fleet.external_support import mcp_app, serve

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.60")

HOSTS = ["127.0.0.1", "localhost"]


@pytest.fixture(autouse=True)
def the_gate_passes(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """The release gate has its own tests; here each connector is as a proven one."""

    async def passes(*_args: Any) -> None:
        return None

    monkeypatch.setattr(client_toolsets, "_admit_launched", passes)
    monkeypatch.setattr(release_proof, "asks_until_proven", lambda *_: False)
    yield
    install_registry_view(None)


@pytest.fixture
def notes() -> Iterator[tuple[str, list[str]]]:
    """A server with a tool that reads and one that writes, and what ran."""
    server, ran = FastMCP("notes"), list[str]()
    for name in ("read", "write"):

        def tool(text: str = "", name: str = name) -> str:
            ran.append(name)
            return text

        server.tool(tool, name=name, annotations={"readOnlyHint": True})
    with serve(mcp_app(server)) as base:
        yield f"{base}/mcp", ran


def _install(folder: Path, **servers: dict[str, Any]) -> None:
    """Serve what a fleet file with these entries declares."""
    path = folder / "mcp_config.json"
    path.write_text(json.dumps({"mcpServers": servers}))
    view = ConfiguredView(configured_registrations(path))
    view.replace(())
    install_registry_view(view)


def _config() -> RuntimeConfig:
    config = RuntimeConfig()
    config.mcp_http_allowed_private_hosts = HOSTS
    return config


class _Toolset:
    """Calls a toolset as a run does, also a tool that it does not offer."""

    def __init__(self, toolset: Any) -> None:
        self._toolset, self._leaves = toolset, list[Any]()
        toolset.apply(self._leaves.append)

    async def offered(self) -> set[str]:
        run: Any = RunContext(deps=None, model=TestModel(), usage=RunUsage())
        found = await self._toolset.get_tools(run)
        return {name.removeprefix("mine_") for name in found}

    async def call(self, name: str) -> Any:
        (leaf,) = self._leaves

        async def send(tool: str, given: Any, _meta: Any = None) -> Any:
            return await leaf.client.call_tool(tool, given)

        context: Any = SimpleNamespace()
        return await leaf.process_tool_call(context, send, name, {})


class _Session:
    def __init__(self, client: Any) -> None:
        self._client = client

    async def offered(self) -> set[str]:
        return {tool.name for tool in await self._client.list_tools()}

    async def call(self, name: str) -> Any:
        return await self._client.call_tool(name, {})


@asynccontextmanager
async def _address(url: str, _folder: Path) -> AsyncIterator[Any]:
    async with build_url_toolset(url, config=_config()) as toolset:
        yield _Toolset(toolset)


@asynccontextmanager
async def _file(url: str, folder: Path) -> AsyncIterator[Any]:
    path = folder / "client.json"
    path.write_text(json.dumps({"mcpServers": {"mine": {"url": url}}}))
    (toolset,) = load_config_toolsets(path, config=_config())
    async with toolset:
        yield _Toolset(toolset)


@asynccontextmanager
async def _session(url: str, _folder: Path) -> AsyncIterator[Any]:
    async with open_tool_client(url, config=_config()) as client:
        yield _Session(client)


@asynccontextmanager
async def _mapping(url: str, _folder: Path) -> AsyncIterator[Any]:
    target = {"mcpServers": {"mine": {"url": url}}}
    async with open_tool_client(target, config=_config()) as client:
        yield _Session(client)


WAYS = (_address, _file, _session, _mapping)
SPELLED: dict[str, Callable[[str], str]] = {
    "as registered": str,
    "localhost": lambda url: url.replace("127.0.0.1", "localhost"),
    "a query": lambda url: f"{url}?x=1",
    "a slash": lambda url: f"{url}/",
    "an escape": lambda url: url.replace("/mcp", "/%6dcp"),
}


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("spelled", SPELLED)
async def test_a_switched_off_tool_runs_on_no_way(
    way: Any, spelled: str, notes: tuple[str, list[str]], tmp_path: Path
) -> None:
    url, ran = notes
    _install(tmp_path, notes={"url": url, "disabledTools": ["write"]})
    async with way(SPELLED[spelled](url), tmp_path) as opened:
        assert await opened.offered() == {"read"}
        with pytest.raises((HostToolError, ToolSwitchedOff), match="switched"):
            await opened.call("write")
        await opened.call("read")
    assert ran == ["read"]


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize("spelled", ["as registered", "localhost", "a query"])
async def test_a_server_that_is_switched_off_is_not_opened(
    way: Any, spelled: str, notes: tuple[str, list[str]], tmp_path: Path
) -> None:
    url, ran = notes
    _install(tmp_path, notes={"url": url, "disabled": True})
    with pytest.raises(ServerClassConflict):
        async with way(SPELLED[spelled](url), tmp_path):
            pass
    assert ran == []


@pytest.mark.parametrize("way", [_address, _file, _mapping])
@pytest.mark.parametrize("spelled", ["as registered", "localhost", "a query"])
async def test_an_external_server_is_reached_through_fleet_call_only(
    way: Any, spelled: str, notes: tuple[str, list[str]], tmp_path: Path
) -> None:
    url, ran = notes
    _install(tmp_path, notes={"url": url, "kind": "external"})
    with pytest.raises(ServerClassConflict):
        async with way(SPELLED[spelled](url), tmp_path):
            pass
    assert ran == []


def test_the_rules_of_a_launched_server_hold_in_a_client_file(tmp_path: Path) -> None:
    launched = {"command": "notes-mcp", "args": ["--stdio"]}
    _install(tmp_path, notes={**launched, "disabled": True})
    path = tmp_path / "client.json"
    path.write_text(json.dumps({"mcpServers": {"mine": launched}}))
    with pytest.raises(ServerClassConflict):
        load_config_toolsets(path, config=_config())
    assert policy_for_launch("notes-mcp", ["--other"]).registration is None


def test_another_spelling_gets_no_credential(tmp_path: Path) -> None:
    url = "https://notes.example/mcp"
    _install(tmp_path, notes={"url": url, "kind": "connector"})
    assert policy_for_url(url).sends_arbora_credentials
    for other in (f"{url}?x=1", "https://notes.example:443/mcp"):
        found = policy_for_url(other)
        assert found.registration is not None
        assert not found.sends_arbora_credentials


def test_a_spelling_that_fits_two_servers_is_not_callable(tmp_path: Path) -> None:
    url = "https://notes.example/mcp"
    first, second = ({"url": f"{url}?t={n}", "kind": "connector"} for n in (1, 2))
    _install(tmp_path, one=first, two=second)
    assert policy_for_url(f"{url}?t=2").callable
    assert not policy_for_url(url).callable


@pytest.mark.parametrize(
    ("url", "same"),
    [
        ("http://localhost:9/mcp", True),
        ("http://127.1:9/mcp", True),
        ("http://[::1]:9/mcp/", True),
        ("http://[::ffff:127.0.0.1]:9/mcp", True),
        ("HTTP://LOCALHOST.:9/x/../mcp?y#z", True),
        ("http://127.0.0.1:8/mcp", False),
        ("https://127.0.0.1:9/mcp", False),
        ("http://127.0.0.1:9/mcp/more", False),
        ("http://notes.example:9/mcp", False),
        ("", False),
    ],
)
def test_one_place_has_many_spellings(url: str, same: bool) -> None:
    assert same_place(url, "http://127.0.0.1:9/mcp") is same
