"""arbora serves the meristem intent contract and adds its own operations."""

from __future__ import annotations

from typing import Any

import pytest

from arbora.mcp_server import runtime
from arbora.mcp_server.host_context import build_host_context


def test_surface_serves_intent_contract_and_registers_host_operations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from arbora.browser_control import mcp as browser_mcp
    from arbora.mcp_server.backing import arbora_surface

    served = object()
    backing = object()
    calls: list[tuple[str, Any, Any]] = []

    def surface(mcp: Any, *, caches: Any, **_: Any) -> Any:
        calls.append(("surface", mcp, None))
        caches.tools["graph_query"] = object()
        return backing

    monkeypatch.setattr(arbora_surface, "register_arbora_surface", surface)
    monkeypatch.setattr(
        browser_mcp,
        "register_browser_control_tools",
        lambda target, tools, browser=None: calls.append(("browser", target, None)),
    )
    from arbora.mcp_server import agent_control

    def rlm(
        mcp: Any,
        tools: Any,
        *,
        client_for_session: Any,
        origins: Any,
        run_port: Any,
        **_: Any,
    ) -> None:
        calls.append(("rlm", mcp, tools))

    monkeypatch.setattr(agent_control, "register_graph_rlm", rlm)
    host = build_host_context()

    runtime._register_graph_tool_surface(served, host=host)

    assert calls == [
        ("surface", served, None),
        # Browser control is an ``act`` operation on the backing server.
        ("browser", backing, None),
        # The RLM operation registers on the backing server at build time and
        # never enters the tool table (ARBORA-FLEET-R029.2).
        ("rlm", backing, host.caches.tools),
        # Without the registry of operations there is no A2A door.
    ]
    # REST dispatches exactly what the intent tools route to.
    assert "graph_query" in host.caches.tools
    assert "graph_rlm" not in host.caches.tools
