"""Every capacity reader counts held leases by the engine's one rule (ARBORA-DEPLOY-R017.17).

The engine counts a lease against its cell only while it is ``granted`` or
``running``. The served read-back of ``capacity.adjust.apply`` and the fleet's
capacity cell view must agree on that set: a lease that is still ``requested``
or ``queued`` holds no slot, and a terminal lease holds none either.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from arbora.api.domain.fleet.error_budget import Partition
from arbora.core.capacity_leases import HOLDING_LEASE_STATES, held_amount
from arbora.fleet.capacity_binding import EngineCapacityPort

#: One lease in every state the engine's lease machine names.
LEASES = [
    {"amount": 1, "state": "requested"},
    {"amount": 2, "state": "queued"},
    {"amount": 4, "state": "granted"},
    {"amount": 8, "state": "running"},
    {"amount": 16, "state": "released"},
    {"amount": 32, "state": "expired"},
    {"amount": 64, "state": "revoked"},
]


@pytest.mark.spec("ARBORA-DEPLOY-R017.17")
def test_only_granted_and_running_leases_hold_capacity() -> None:
    assert HOLDING_LEASE_STATES == {"granted", "running"}
    assert held_amount(LEASES) == 12
    assert held_amount(None) == 0


@pytest.mark.spec("ARBORA-DEPLOY-R017.17")
def test_the_fleet_cell_view_counts_by_the_same_rule() -> None:
    async def send(method: str, params: dict[str, Any], tenant: str) -> Any:
        assert method == "CapacityStatus"
        return {
            "cells": [{"cell_id": "fleet:child", "capacity": 100, "epoch": 3}],
            "leases": LEASES,
        }

    port = EngineCapacityPort(send, clock_ms=lambda: 0)
    view = asyncio.run(
        port.cell(
            Partition(
                tenant="t", child="child", operation_class="read", policy_revision="1"
            )
        )
    )
    assert view.measured_load == held_amount(LEASES) == 12
    assert view.available_headroom == 88
