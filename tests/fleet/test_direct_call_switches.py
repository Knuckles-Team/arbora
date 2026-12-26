"""A direct call to a server of the fleet asks the switches first (ARBORA-FLEET-R101.60)."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.fleet.plan_confirmation import PlanConfirmations
from arbora.core.settings import RuntimeConfig, mcp_config_path
from arbora.fleet.child_resilience import ChildRuntime
from arbora.fleet.child_send import ToolSwitchedOff, send_to_child
from arbora.fleet.configured_fleet import configured_registrations
from arbora.fleet.server_registry import registry_view
from arbora.fleet_tool_call import FleetToolCallError, call_fleet_tool
from tests.fleet.external_support import (
    SpyApp,
    declare,
    mcp_app,
    serve,
    tool_server,
)

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.60")
OFF = "the deployment switched this tool off"


@pytest.fixture
def server() -> Iterator[tuple[str, SpyApp]]:
    app = mcp_app(tool_server())
    with serve(app) as base:
        yield f"{base}/mcp", app


async def _call(tool: str = "echo", **more: Any) -> Any:
    return await call_fleet_tool(
        read_only=False,
        tool=tool,
        params={"text": "hi"},
        params_style="kwargs",
        actor=SimpleNamespace(actor_id="usr:1", tenant_id="t1"),
        config=RuntimeConfig(),
        exchange=lambda _audience: "token",
        **more,
    )


@pytest.mark.parametrize(
    ("switches", "said"),
    [
        ({"disabledTools": ["ec*"]}, OFF),
        ({"enabledTools": ["other"]}, OFF),
        ({"disabled": True}, OFF),
        ({"disabledTools": "echo"}, "not valid at disabledTools"),
    ],
)
async def test_a_tool_that_is_switched_off_is_refused_before_anything_opens(
    switches: dict[str, Any],
    said: str,
    server: tuple[str, SpyApp],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    url, app = server
    entry = {"url": url, "allowed_private_hosts": ["127.0.0.1"]}
    config = tmp_path / "mcp.json"
    monkeypatch.setenv("ARBORA_MCP_CONFIG_FILE", str(config))
    config.write_text(json.dumps({"mcpServers": {"notes": {**entry, **switches}}}))
    with pytest.raises(FleetToolCallError, match=said):
        await _call(server="notes")
    assert not app.requests
    config.write_text(json.dumps({"mcpServers": {"notes": entry}}))
    assert await _call(server="notes")
    assert app.requests


@pytest.mark.parametrize("by", ["server", "url"])
async def test_the_registration_of_an_outside_server_is_asked_as_well(
    by: str, server: tuple[str, SpyApp], registry: Any
) -> None:
    url, app = server
    entry = {"url": url, "kind": "external", "allowed_private_hosts": ["127.0.0.1"]}
    named = {"server": {"server": "notes"}, "url": {"url": url}}[by]

    def registered(**switches: Any) -> None:
        declare({"notes": {**entry, **switches}})
        view = registry_view()
        assert view is not None
        for item in configured_registrations(mcp_config_path()).values():
            view.put(item.model_copy(update={"effects": {"echo": "read"}}))

    registered(disabledTools=["echo"])
    with pytest.raises(FleetToolCallError, match=OFF):
        await _call(**named)
    assert not app.requests
    registered()
    assert "echo:hi" in str(await _call(**named))


async def test_the_last_line_before_a_server_asks_once_more() -> None:
    sent: list[Any] = []

    async def call_tool(*given: Any, **options: Any) -> str:
        sent.append((*given, options))
        return "done"

    session = SimpleNamespace(call_tool=call_tool)
    with pytest.raises(ToolSwitchedOff, match=OFF):
        await send_to_child(session, "wipe", {}, lambda name: name != "wipe", meta=1)
    assert not sent
    assert await send_to_child(session, "echo", {"a": 1}, bool, meta=1) == "done"
    assert sent == [("echo", {"a": 1}, {"meta": 1})]


async def test_a_shared_session_asks_the_switches_before_it_sends() -> None:
    """Also when the check in front of the runtime is missing on some way."""
    sent: list[str] = []

    async def call_tool(name: str, _arguments: Any) -> str:
        sent.append(name)
        return "done"

    runtime = ChildRuntime(
        "notes",
        {"disabledTools": ["wi*"]},
        confirmations=PlanConfirmations(),
        config=RuntimeConfig(),
    )
    session = type("Session", (), {"call_tool": staticmethod(call_tool)})()
    runtime.adopt_sessions([session])
    with pytest.raises(ToolSwitchedOff):
        await runtime.call_tool("wipe", {})
    assert await runtime.call_tool("echo", {}) == "done"
    assert sent == ["echo"]
