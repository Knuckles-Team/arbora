"""The served gateway passes every catalog read that an operation makes."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.fleet.gateway_ops import FleetGateway
from arbora.fleet.multiplexer_ops import MultiplexerOps
from arbora.mcp_server.fleet_composition import LateFleetGateway

CALLER = SimpleNamespace(effective_scopes=frozenset({"mcp:discover"}), session=None)


class _Catalog:
    async def server_groups(self, caller: Any, servers: Any) -> dict[str, str]:
        return dict.fromkeys(servers, "office")

    async def with_capability(self, caller: Any, capability: str) -> tuple[str, ...]:
        return (capability,)

    async def get(self, item_id: str, caller: Any) -> str:
        return item_id

    async def tool_counts(self) -> dict[str, int]:
        return {"mail": 2, "bank": 3, "hidden": 1}

    async def tool_names(self, caller: Any) -> dict[str, list[str]]:
        return {"mail": ["read", "send"], "bank": ["balance"]}


def _served() -> LateFleetGateway:
    ops = object.__new__(MultiplexerOps)
    ops.__dict__["catalog"] = _Catalog()
    unused: Any = None
    gateway = FleetGateway(
        tool_for=unused,
        policy_check=unused,
        delegated_call=unused,
        confirming_tools=unused,
        catalog_ops=ops,
    )
    late = LateFleetGateway()
    late.bind(gateway, ops)
    return late


@pytest.mark.spec("ARBORA-FLEET-R086")
async def test_the_group_of_each_server_is_read_through_the_gateway() -> None:
    assert await _served().server_groups(CALLER, ["mail"]) == {"mail": "office"}


@pytest.mark.spec("ARBORA-OPS-R065.3")
async def test_the_providers_of_a_capability_are_read_through_the_gateway() -> None:
    found = await _served().with_capability(CALLER, "meeting_summary")
    assert found == ("meeting_summary",)
    assert await _served().catalog_item(CALLER, "mail/send") == "mail/send"


@pytest.mark.spec("ARBORA-OPS-R866.1")
async def test_a_question_about_tools_names_what_its_caller_sees() -> None:
    """A server counts as a whole only while none of its tools is hidden."""
    seen = await _served().tool_set(CALLER)
    assert seen == {"servers": ["mail"], "tools": ["bank/balance"]}


@pytest.mark.spec("ARBORA-FLEET-R086")
@pytest.mark.spec("ARBORA-IDENTITY-R022")
@pytest.mark.parametrize("held", [(), ("admin", "kg:admin", "mcp:admin")])
async def test_a_caller_without_the_right_reads_nothing(held: tuple[str, ...]) -> None:
    """The rights of an administrator are no right to the catalog."""
    stranger = SimpleNamespace(effective_scopes=frozenset(held), session=None)
    for read in (
        _served().server_groups(stranger, ["mail"]),
        _served().with_capability(stranger, "meeting_summary"),
        _served().catalog_item(stranger, "mail/send"),
        _served().tool_set(stranger),
    ):
        with pytest.raises(PermissionError):
            await read
