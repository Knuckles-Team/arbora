"""Connector desired status on ``fleet.status`` (ARBORA-OPS-R973)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.ops import fleet


class Gateway:
    async def status(self, caller: Any, **params: Any) -> dict[str, Any]:
        return {
            "children": {
                "alpha": {"state": "up"},
                "beta": {"state": "down"},
                "gamma": {"state": "up"},
            }
        }


class Control:
    def __init__(self) -> None:
        self.asked: list[tuple[str, ...]] = []

    async def desired_statuses(
        self, caller: Any, servers: tuple[str, ...]
    ) -> dict[str, str]:
        self.asked.append(servers)
        # Beta is down yet enabled: the status is not inferred from connection state.
        return {
            "alpha": "enabled",
            "beta": "enabled",
            "gamma": "quarantined",
            "stray": "disabled",
        }


def _context(control: Any) -> Any:
    services: dict[str, Any] = {"fleet_gateway": Gateway()}
    if control is not None:
        services["connector_control"] = control
    return SimpleNamespace(caller=SimpleNamespace(tenant="tenant-a"), services=services)


@pytest.mark.spec("ARBORA-OPS-R973")
@pytest.mark.asyncio
async def test_status_entries_carry_desired_status_from_control_plane() -> None:
    op = next(o for o in fleet.operations() if o.id == "fleet.status")
    control = Control()
    answer = await fleet.handle_fleet_operation(_context(control), {}, op)
    children = answer["value"]["children"]
    assert {n: c["desired_status"] for n, c in children.items()} == {
        "alpha": "enabled",
        "beta": "enabled",
        "gamma": "quarantined",
    }
    assert control.asked == [("alpha", "beta", "gamma")]
    bare = await fleet.handle_fleet_operation(_context(None), {}, op)
    assert {c["desired_status"] for c in bare["value"]["children"].values()} == {None}
