"""Pinned direct tools share the door's authorization and preview (ARBORA-HARNESS-PLUGINS-R025)."""

from __future__ import annotations

import asyncio

import pytest
from fastmcp import Client, FastMCP

from arbora.api.mcp import pinned
from tests.mcp_server._served_door import projection


def _weak():
    from tests.api._support import make_verified_caller

    return make_verified_caller("fleet:read")()


def _served(monkeypatch: pytest.MonkeyPatch, ops: str, limit: str | None = None):
    monkeypatch.setenv("ARBORA_PINNED_TOOLS", ops)
    if limit:
        monkeypatch.setenv("ARBORA_PINNED_TOOLS_MAX", limit)
    mcp = FastMCP("probe")
    for tool in pinned.make_all(projection()):
        mcp.add_tool(tool)
    return mcp


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R025")
def test_a_pinned_op_is_a_tool_with_the_same_authorization_and_preview(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mcp = _served(monkeypatch, "fleet.city.layout, fleet.city.edit_layer.put")

    async def run() -> None:
        async with Client(mcp) as client:
            names = {t.name for t in await client.list_tools()}
            assert names == {"fleet_city_layout", "fleet_city_edit_layer_put"}
            read = await client.call_tool("fleet_city_layout", {})
            assert read.structured_content["ok"] is True
            args = {
                "edits": [{"pin": "building:one", "cell": "2:2"}],
                "base_version": 3,
            }
            preview = await client.call_tool("fleet_city_edit_layer_put", args)
            plan = preview.structured_content["meta"]["plan"]
            assert preview.structured_content["result"] is None
            # The same preview and resubmit as the write tool of the door.
            again = plan["resubmit"]["arguments"]
            done = await client.call_tool(
                "fleet_city_edit_layer_put",
                {**args, "plan_ref": again["plan_ref"], "execute": True},
            )
            assert done.structured_content["result"]["value"]["version"] == 4
            # A caller without the scope is refused by the door, as for `write`.
            weak = FastMCP("weak")
            for tool in pinned.make_all(projection(who=_weak)):
                weak.add_tool(tool)
        async with Client(weak) as client:
            refused = await client.call_tool("fleet_city_edit_layer_put", args)
            assert refused.structured_content["ok"] is False
            assert refused.structured_content["error"]["code"]

    asyncio.run(run())


@pytest.mark.spec("ARBORA-HARNESS-PLUGINS-R025")
def test_unknown_and_over_limit_pins_refuse_and_default_is_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("ARBORA_PINNED_TOOLS", raising=False)
    assert pinned.pinned_ops() == () and pinned.make_all(projection()) == []
    with pytest.raises(pinned.PinnedToolsRefused) as unknown:
        _served(monkeypatch, "no.such.op")
    assert unknown.value.code == "PINNED_TOOL_UNKNOWN"
    with pytest.raises(pinned.PinnedToolsRefused) as over:
        _served(monkeypatch, "fleet.city.layout,fleet.city.rules", limit="1")
    assert over.value.code == "PINNED_TOOLS_OVER_LIMIT"
