"""The WebUI co-service submits to FastMCP's one served event loop."""

from __future__ import annotations

import asyncio
import contextvars
import threading
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from fastmcp.exceptions import ToolError

from arbora.core.settings import RuntimeConfig
from arbora.fleet.multiplexer import MCPMultiplexer
from arbora.fleet.shared_multiplexer import (
    ServedMultiplexerBindingError,
    _reset_served_multiplexer_for_tests,
    bind_served_multiplexer,
    claim_served_multiplexer_loop,
    get_served_multiplexer,
    run_on_served_multiplexer,
)
from arbora.mcp_server.host_caches import ToolTable
from arbora.mcp_server.webui_mcp_delegation import webui_mcp_delegation_helpers
from arbora.security.actor_context import ActorContext, ActorType, SessionUse, use_actor
from arbora.security.process_authority import ProcessAuthority
from arbora.security.session import GraphSession, current_session, use_session
from tests.fleet.catalog_fixture import (
    attach_multiplexer_from_fixture,
    multiplexer_from_fixture,
)


@pytest.fixture(autouse=True)
def reset_binding() -> Iterator[None]:
    _reset_served_multiplexer_for_tests()
    yield
    _reset_served_multiplexer_for_tests()


class _LoopOwner:
    def __init__(self, mux: object):
        self.mux = cast(MCPMultiplexer, mux)
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        asyncio.set_event_loop(self.loop)
        bind_served_multiplexer(self.mux)
        self.loop.call_soon(self._claim)
        self.loop.run_forever()
        self.loop.close()

    def _claim(self) -> None:
        claim_served_multiplexer_loop(self.mux)
        self.ready.set()

    def start(self) -> None:
        self.thread.start()
        assert self.ready.wait(timeout=2)

    def close(self) -> None:
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(timeout=2)


def test_cross_loop_submission_preserves_identity_context_and_object() -> None:
    mux = object()
    owner = _LoopOwner(mux)
    actor = contextvars.ContextVar[str]("actor", default="missing")
    owner.start()
    try:

        async def caller() -> tuple[bool, str, int]:
            actor.set("webui-user")

            async def inspect(served: MCPMultiplexer) -> tuple[bool, str, int]:
                return served is mux, actor.get(), threading.get_ident()

            return await run_on_served_multiplexer(inspect)

        same, observed_actor, thread_id = asyncio.run(caller())
        assert same is True
        assert observed_actor == "webui-user"
        assert thread_id == owner.thread.ident
    finally:
        owner.close()


def test_raw_authority_fails_closed_off_owner_loop() -> None:
    owner = _LoopOwner(object())
    owner.start()
    try:
        with pytest.raises(ServedMultiplexerBindingError, match="owner loop"):
            asyncio.run(get_served_multiplexer())
    finally:
        owner.close()


@pytest.mark.asyncio
async def test_lifespan_claims_owner_before_any_mcp_request(tmp_path: Any) -> None:
    from fastmcp import FastMCP

    config = tmp_path / "mcp.json"
    config.write_text('{"mcpServers": {}}', encoding="utf-8")
    host = FastMCP("startup-owner-proof")
    mux = attach_multiplexer_from_fixture(host, config)

    async with host._lifespan_manager():

        async def identity(served: MCPMultiplexer) -> bool:
            return served is mux

        assert await run_on_served_multiplexer(identity) is True


def test_webui_helpers_use_one_owner_loop_for_inventory_call_and_resource() -> None:
    class FakeMultiplexer:
        def __init__(self) -> None:
            self.fleet = SimpleNamespace(config=RuntimeConfig())
            self.calls: list[tuple[str, int, Any]] = []
            self.children: dict[str, Any] = {}

        def load_catalog(self) -> dict[str, Any]:
            return {"docs": {"url": "https://d.example/mcp", "readers": ["owner-a"]}}

        async def delegated_server_tools(self, server: str) -> list[dict[str, Any]]:
            self.calls.append(("list", threading.get_ident(), server))
            return [{"name": "search"}]

    mux = FakeMultiplexer()
    owner = _LoopOwner(mux)
    owner.start()
    try:
        tools_of_host = ToolTable(ProcessAuthority(config=RuntimeConfig()))
        answers: dict[str, Any] = {
            "search": {"ok": True, "result": {"value": {"hits": 2}}, "meta": {}},
            "delete": {
                "ok": True,
                "result": None,
                "meta": {"plan": {"plan_ref": "plan:1"}},
            },
            "hidden": {"ok": False, "error": {"code": "SCOPE_REQUIRED"}},
        }

        async def act(*, op: str, params: dict[str, Any]) -> dict[str, Any]:
            session = current_session()
            assert session is not None and session.actor.actor_id == "owner-a"
            mux.calls.append(("call", threading.get_ident(), (op, params)))
            return answers[params["tool"]]

        async def ask(*, op: str, params: dict[str, Any]) -> dict[str, Any]:
            session = current_session()
            assert session is not None and session.actor.actor_id == "owner-a"
            mux.calls.append(("read", threading.get_ident(), (op, params)))
            read = {"uri": params["uri"], "text": "<main />", "mimeType": "text/html"}
            return {"ok": True, "result": {"value": read}, "meta": {}}

        tools_of_host.bind_verb("act", act)
        tools_of_host.bind_verb("ask", ask)
        helpers = webui_mcp_delegation_helpers(tools_of_host)

        async def refused(tool: str) -> str:
            with pytest.raises(ToolError) as refusal:
                await helpers["call_mcp_tool"](
                    server_name="docs", tool_name=tool, arguments={}
                )
            return str(refusal.value)

        async def exercise() -> tuple[Any, Any, Any]:
            tools = await helpers["list_mcp_server_tools"](server_name="docs")
            result = await helpers["call_mcp_tool"](
                server_name="docs", tool_name="search", arguments={"q": "x"}
            )
            assert await refused("delete") == "CONFIRMATION_REQUIRED"
            assert await refused("hidden") == "SCOPE_REQUIRED"
            resource = await helpers["read_mcp_resource"](
                server_name="docs", uri="ui://docs/main"
            )
            return tools, result, resource

        actor = ActorContext(
            actor_id="owner-a",
            actor_type=ActorType.HUMAN,
            tenant_id="tenant-a",
            roles=("mcp:delegate",),
            authenticated=True,
            used_by=SessionUse.REQUEST,
        )
        session = GraphSession(
            actor=actor,
            tenant="tenant-a",
            scopes=frozenset({"mcp:delegate"}),
            policy_version="test",
            audience="test",
        )
        with use_actor(actor), use_session(session):
            tools, result, resource = asyncio.run(exercise())
        assert tools == [{"name": "search"}]
        assert result == {"hits": 2}
        params = {"server": "docs", "tool": "search", "arguments": {"q": "x"}}
        assert mux.calls[1][2] == ("fleet.call", params)
        assert resource["text"] == "<main />"
        asked = {"server": "docs", "uri": "ui://docs/main"}
        assert mux.calls[-1][2] == ("fleet.resources.read", asked)
        assert [call[0] for call in mux.calls] == [
            "list",
            "call",
            "call",
            "call",
            "read",
        ]
        assert {call[1] for call in mux.calls} == {owner.thread.ident}
    finally:
        owner.close()


@pytest.mark.asyncio
async def test_native_delegation_uses_served_probe_child_pool_and_bounds(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = tmp_path / "mcp.json"
    config.write_text('{"mcpServers": {}}', encoding="utf-8")
    mux = multiplexer_from_fixture(config)
    monkeypatch.setattr(
        "arbora.fleet.multiplexer.require_fleet_capability", lambda *_args: None
    )
    monkeypatch.setattr(
        "arbora.fleet.child_mounts.require_fleet_capability", lambda *_args: None
    )
    mux.probe.probe_server = AsyncMock(  # type: ignore[method-assign]
        return_value={"tools": [{"name": "search", "inputSchema": {}}], "error": None}
    )
    mux.mounts.mount_child = AsyncMock(return_value=[])  # type: ignore[method-assign]
    mux.tool_to_server["docs__search"] = ("docs", "search")
    mux.call_proxied_tool = AsyncMock(  # type: ignore[method-assign]
        return_value=SimpleNamespace(
            structured_content={"result": {"hits": 2}}, content=[]
        )
    )
    resource_session = SimpleNamespace(
        read_resource=AsyncMock(
            return_value=SimpleNamespace(
                contents=[SimpleNamespace(text="<main />", mime_type="text/html")]
            )
        )
    )
    mux.sessions["docs"] = cast(Any, resource_session)

    assert await mux.delegated_server_tools("docs") == [
        {"name": "search", "inputSchema": {}}
    ]
    assert await mux.delegate_server_tool(
        server_name="docs",
        tool_name="search",
        arguments={"q": "graph"},
        timeout=1.0,
    ) == {"hits": 2}
    assert await mux.read_server_resource(
        server_name="docs", uri="ui://docs/main", timeout=1.0
    ) == {
        "uri": "ui://docs/main",
        "text": "<main />",
        "mimeType": "text/html",
    }
    mux.mounts.mount_child.assert_awaited()
    mux.call_proxied_tool.assert_awaited_once_with("docs__search", {"q": "graph"})


@pytest.mark.asyncio
async def test_served_intent_inventory_and_call_preserve_caller_session(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    from fastmcp import FastMCP
    from fastmcp.exceptions import ToolError

    from arbora.security.actor_context import ActorContext, ActorType, use_actor
    from arbora.security.session import GraphSession, current_session, use_session

    host = FastMCP("served-intent-regression")

    @host.tool()
    async def find() -> dict[str, str]:
        session = current_session()
        assert session is not None
        return {"owner": session.actor.actor_id, "tenant": session.tenant}

    @host.tool()
    async def unregistered() -> str:
        raise AssertionError("unregistered tool must never execute")

    tools = ToolTable(ProcessAuthority(config=RuntimeConfig()))
    tools.bind_verb("find", find)
    config = tmp_path / "mcp.json"
    config.write_text('{"mcpServers": {}}', encoding="utf-8")
    mux = attach_multiplexer_from_fixture(host, config)
    helpers = webui_mcp_delegation_helpers(tools)
    try:
        async with host._lifespan_manager():
            for owner, tenant in (("owner-a", "tenant-a"), ("owner-b", "tenant-b")):
                actor = ActorContext(
                    actor_id=owner,
                    actor_type=ActorType.HUMAN,
                    tenant_id=tenant,
                    roles=("mcp:discover", "mcp:delegate"),
                    authenticated=True,
                    used_by=SessionUse.REQUEST,
                )
                session = GraphSession(
                    actor=actor,
                    tenant=tenant,
                    scopes=frozenset({"mcp:discover", "mcp:delegate"}),
                    policy_version="test",
                    audience="test",
                )
                with use_actor(actor), use_session(session):
                    listed = await helpers["list_mcp_server_tools"](
                        server_name="arbora"
                    )
                    assert [tool["name"] for tool in listed] == ["find"]
                    assert await helpers["call_mcp_tool"](
                        server_name="arbora", tool_name="find", arguments={}
                    ) == {"owner": owner, "tenant": tenant}
                    with pytest.raises(ToolError, match="unavailable"):
                        await helpers["call_mcp_tool"](
                            server_name="arbora", tool_name="unregistered", arguments={}
                        )
    finally:
        await mux.aclose()
