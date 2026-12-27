"""ARBORA-HOST-R017: the WebUI inventory lists native Arbora tools.

The ``arbora`` server is listed from the served host's registered tool
surface. It is never probed as a fleet catalog child.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp.exceptions import ToolError

from arbora.core.settings import RuntimeConfig
from arbora.mcp_server import webui_mcp_delegation as mcp_delegation
from arbora.mcp_server.host_caches import ToolTable
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.process_authority import ProcessAuthority
from arbora.security.session import GraphSession, use_session

pytestmark = pytest.mark.spec("ARBORA-HOST-R017")


class _FakeMux:
    def __init__(self) -> None:
        self._host_mcp = object()
        self.fleet = SimpleNamespace(config=RuntimeConfig())
        self.child_probes: list[str] = []
        self.children: dict[str, Any] = {}

    def load_catalog(self) -> dict[str, Any]:
        login = {"url": "https://media.example/mcp"}
        return {
            "jellyfin": {**login, "readers": ["usr:ada"]},
            "journal": {**login, "writers": ["usr:ada"]},
        }

    async def delegated_server_tools(self, server_name: str) -> list[dict[str, Any]]:
        self.child_probes.append(server_name)
        return [{"name": f"{server_name}_tool"}]


#: The host tool table of the delegation under test.
_TOOLS = ToolTable(ProcessAuthority(config=RuntimeConfig()))
_TOOLS["graph_registered"] = object()
_TOOLS.bind_verb("find", object())


@pytest.fixture
def mux(monkeypatch: pytest.MonkeyPatch) -> _FakeMux:
    fake = _FakeMux()

    async def run_on_served(operation: Any) -> Any:
        return await operation(fake)

    host_tools = {
        "find": SimpleNamespace(description="discover", parameters={"type": "object"}),
        "graph_registered": SimpleNamespace(description="registered", parameters=None),
        "unregistered_leak": SimpleNamespace(description="hidden", parameters={}),
    }
    monkeypatch.setattr(mcp_delegation, "run_on_served_multiplexer", run_on_served)
    monkeypatch.setattr(mcp_delegation, "require_fleet_capability", lambda kind: None)
    monkeypatch.setattr(mcp_delegation, "provider_tools", lambda host: host_tools)
    return fake


def _list(server_name: str) -> list[dict[str, Any]]:
    helpers = mcp_delegation.webui_mcp_delegation_helpers(_TOOLS)

    async def _call() -> list[dict[str, Any]]:
        return await helpers["list_mcp_server_tools"](server_name=server_name)

    return asyncio.run(_call())


def test_native_server_lists_registered_tools_without_a_child_probe(
    mux: _FakeMux,
) -> None:
    tools = _list(mcp_delegation.NATIVE_SERVER_NAME)
    assert [tool["name"] for tool in tools] == ["find", "graph_registered"]
    assert tools[0]["inputSchema"] == {"type": "object"}
    assert tools[1]["inputSchema"] == {}
    assert mux.child_probes == []


def _as(person: str) -> GraphSession:
    actor = ActorContext(
        actor_id=person,
        actor_type=ActorType.HUMAN,
        tenant_id="tenant-a",
        roles=("mcp:discover",),
        authenticated=True,
        used_by=SessionUse.REQUEST,
        person_id=person,
    )
    return GraphSession(actor=actor, tenant="tenant-a")


@pytest.mark.parametrize("server", ["jellyfin", "journal"])
def test_a_child_server_is_probed_through_the_catalog(
    mux: _FakeMux, server: str
) -> None:
    with use_session(_as("usr:ada")):
        assert _list(server) == [{"name": f"{server}_tool"}]
    assert mux.child_probes == [server]


@pytest.mark.spec("ARBORA-IDENTITY-R047")
def test_who_is_on_no_list_of_a_server_reads_no_tool_of_it(mux: _FakeMux) -> None:
    with use_session(_as("usr:bob")), pytest.raises(ToolError, match="POLICY_DENIED"):
        _list("jellyfin")
    with pytest.raises(ToolError, match="session required"):
        _list("jellyfin")
    assert mux.child_probes == []


def test_native_listing_refuses_when_the_host_surface_is_absent(
    mux: _FakeMux,
) -> None:
    mux._host_mcp = None
    with pytest.raises(ToolError):
        _list(mcp_delegation.NATIVE_SERVER_NAME)
    assert mux.child_probes == []
