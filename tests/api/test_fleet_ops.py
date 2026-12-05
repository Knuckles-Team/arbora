"""Connector desired status on fleet.status (ARBORA-OPS-R973)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

from arbora.api.ops import fleet
from arbora.api.registry import OpSpec


class _Gateway:
    async def status(self, caller: Any, **params: Any) -> dict[str, Any]:
        return {
            "children": {
                "arr-mcp": {"state": "connected"},
                "kafka-mcp": {"state": "connected"},
                "gone-mcp": {"state": "failed"},
            },
            "servers": [],
        }


def _context(reader: Any) -> Any:
    services: dict[str, Any] = {"fleet_gateway": _Gateway()}
    if reader is not None:
        services["connector_desired_status"] = reader
    return SimpleNamespace(caller=SimpleNamespace(tenant="tenant-a"), services=services)


async def _status(reader: Any) -> dict[str, Any]:
    op = cast(OpSpec, SimpleNamespace(id="fleet.status"))
    answer = await fleet.handle_fleet_operation(_context(reader), {}, op)
    return answer["value"]["children"]


@pytest.mark.spec("ARBORA-OPS-R973")
@pytest.mark.asyncio
async def test_status_entries_carry_desired_status_from_control_plane() -> None:
    plane = {"arr-mcp": "enabled", "kafka-mcp": "quarantined", "gone-mcp": "disabled"}
    seen: list[tuple[str, str]] = []

    def reader(caller: Any, server: str) -> str | None:
        seen.append((caller.tenant, server))
        return plane.get(server)

    children = await _status(reader)
    # The target is the control plane's, whatever the connection state says.
    assert {name: row["desired_status"] for name, row in children.items()} == plane
    assert children["gone-mcp"]["state"] == "failed"
    assert ("tenant-a", "arr-mcp") in seen
    # An unknown or invalid value is null, never inferred from the connection.
    odd = await _status(
        lambda caller, server: "paused" if server == "arr-mcp" else None
    )
    assert all(row["desired_status"] is None for row in odd.values())
    # No bound control plane: the field is present and null.
    assert all(row["desired_status"] is None for row in (await _status(None)).values())
