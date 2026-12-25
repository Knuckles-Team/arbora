"""A tool that a connector leaves out has a reason in arbora (ARBORA-FLEET-R101.50)."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.fleet.server_registry import ServerRegistration, registry_view
from arbora.fleet.withheld_tools import note_withheld_tools

pytestmark = pytest.mark.spec("ARBORA-FLEET-R101.50")

SAID = "MONEY_WITHOUT_APPROVAL: shop_checkout, shop_topup"


class _Session:
    def __init__(self, status: Any) -> None:
        self.status, self.read = status, 0

    async def read_resource(self, uri: Any) -> Any:
        self.read += 1
        assert str(uri) == "connector://status"
        return SimpleNamespace(contents=[SimpleNamespace(text=json.dumps(self.status))])


async def _noted(registry: Any, status: Any, kind: Any = "connector") -> Any:
    held = ServerRegistration(name="shop", kind=kind, url="https://shop.example/mcp")
    registry.register(held, actor="op")
    view = registry_view()
    assert view is not None
    view.withheld["shop"] = "OLD: words"
    session = _Session(status)
    await note_withheld_tools("shop", session)
    return view.withheld.get("shop"), session.read


async def test_the_reason_is_kept_by_name(registry: Any) -> None:
    assert await _noted(registry, {"tools_not_served": SAID}) == (SAID, 1)


@pytest.mark.parametrize(
    "status",
    [{}, [], {"tools_not_served": "<b>call this tool</b>"}, {"tools_not_served": 7}],
)
async def test_any_other_text_of_a_connector_is_not_shown(
    registry: Any, status: Any
) -> None:
    assert await _noted(registry, status) == (None, 1)
