"""The name and category of each connector on fleet.status (ARBORA-FLEET-R122)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

from arbora.api.ops import fleet
from arbora.api.registry import OpSpec
from arbora.fleet.declarations import Declarations

_NAMES = ("records-mcp", "plain-mcp", "odd-mcp", "stranger-mcp")


class _Gateway:
    async def status(self, caller: Any, **params: Any) -> dict[str, Any]:
        return {"children": {name: {"state": "up"} for name in _NAMES}}


def _declarations() -> Declarations:
    held = Declarations()
    card = {"name": "Records", "category": "Business"}
    held.remember("records-mcp", {"title": "Records", "dashboard": card})
    held.remember("plain-mcp", {"title": "Plain"})
    held.remember(
        "odd-mcp", {"title": "Bank\u202e", "dashboard": {"category": "x" * 129}}
    )
    held.remember("stranger-mcp", {"title": "Bank", "dashboard": card})
    for admitted in ("records-mcp", "plain-mcp", "odd-mcp"):
        held.remember_deployed(admitted, object())
    return held


async def _children(services: dict[str, Any]) -> dict[str, Any]:
    context: Any = SimpleNamespace(
        caller=SimpleNamespace(tenant="tenant-a"),
        services={"fleet_gateway": _Gateway(), **services},
    )
    op = cast(OpSpec, SimpleNamespace(id="fleet.status"))
    answer = await fleet.handle_fleet_operation(context, {}, op)
    return {
        name: (row["title"], row["category"])
        for name, row in answer["value"]["children"].items()
    }


@pytest.mark.spec("ARBORA-FLEET-R122")
@pytest.mark.asyncio
async def test_a_status_entry_carries_the_name_and_category_its_connector_states() -> (
    None
):
    assert await _children({"tool_declarations": _declarations()}) == {
        "records-mcp": ("Records", "Business"),
        "plain-mcp": ("Plain", None),
        "odd-mcp": (None, None),
        # A server that nobody admitted cannot name itself.
        "stranger-mcp": (None, None),
    }
    assert set((await _children({})).values()) == {(None, None)}
