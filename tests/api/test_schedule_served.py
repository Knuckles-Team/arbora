"""A scheduled agent run over the real engine and the served MCP surface.

The owner runs this test against a booted engine (ARBORA-OPS-R022.2.10). It needs
the engine scheduler to tick; it polls the tick history with a bounded deadline
and never sleeps for a fixed time.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterator
from typing import Any

import pytest

from tests.test_real_boot import (
    _booted_stack,
    _mcp_session,
    _paced_native_read,
    _post_op_keyed,
    _structured,
    pytestmark,  # noqa: F401 -- the module's heavy-boot marks
)

TICK_DEADLINE_S = 90.0


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    """A booted stack whose operator token holds the schedule scopes.

    ``schedules.create`` needs ``loops:control`` and ``schedules.runs`` needs
    ``loops:read``; the shared stack's token carries neither.
    """
    with _booted_stack(extra_token_roles=("loops:read", "loops:control")) as booted:
        yield booted


async def _ticks(client: Any, name: str) -> list[dict[str, Any]]:
    answer = _structured(
        await _paced_native_read(client, "schedules.runs", {"name": name, "limit": 20})
    )
    value = answer.get("result", answer).get("value", {})
    return list(value.get("ticks", []))


async def _until(client: Any, name: str, count: int) -> list[dict[str, Any]]:
    deadline = time.monotonic() + TICK_DEADLINE_S
    ticks: list[dict[str, Any]] = []
    while time.monotonic() < deadline:
        ticks = await _ticks(client, name)
        if len(ticks) >= count:
            return ticks
        await asyncio.sleep(2.0)
    raise AssertionError(f"schedule {name} reported {len(ticks)} ticks, wanted {count}")


@pytest.mark.usefixtures("default_agent_registered")
@pytest.mark.spec("ARBORA-OPS-R022.2.10")
async def test_scheduled_agent_run_fires_pauses_and_reports_over_mcp(
    stack: dict[str, Any],  # noqa: F811
) -> None:
    """A scheduled agent run fires, pauses and reports.

    Blocked on MEDULLA-PLACEMENT-R751.762.1 (schedule kind ``agent_run``): until a
    medulla wheel carrying it is in the stack, the engine refuses the schedule
    with INVALID_SCHEDULE.
    """
    name = f"served-{int(time.time())}"
    _post_op_keyed(
        stack,
        "schedules.create",
        {
            "name": name,
            "task_kind": "agent_run",
            "spec": {
                "interval": {"every_ms": 1000, "start_ms": int(time.time() * 1000)}
            },
            "period_s": 1,
            "max_run_s": 30,
            "max_tokens": 1000,
        },
    )
    async with await _mcp_session(stack) as client:
        fired = await _until(client, name, 1)
        assert all(tick.get("outcome") for tick in fired)
        _post_op_keyed(stack, "schedules.pause", {"name": name})
        settled = len(await _ticks(client, name))
        await asyncio.sleep(3.0)
        assert len(await _ticks(client, name)) == settled
        _post_op_keyed(stack, "schedules.resume", {"name": name})
        resumed = await _until(client, name, settled + 1)
        assert len(resumed) > settled
