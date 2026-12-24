"""A schedule over the real engine and the served MCP surface.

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
FIRED, PAUSED, OVERLAP = ("fired", ""), ("skipped", "paused"), ("skipped", "overlap")


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    """A booted stack whose operator token holds the schedule scopes.

    ``schedules.create`` needs ``loops:control``; ``schedules.runs`` needs ``loops:read``,
    and ``jobs:write`` because the engine asks for it. The shared stack's token has none.
    """
    scopes = ("loops:read", "loops:control", "jobs:write")
    with _booted_stack(extra_token_roles=scopes) as booted:
        yield booted


async def _ticks(client: Any, name: str) -> list[dict[str, Any]]:
    answer = _structured(
        await _paced_native_read(client, "schedules.runs", {"name": name, "limit": 20})
    )
    assert answer.get("ok") is True, answer  # a refusal is no empty history
    return list(answer["result"]["value"]["ticks"])


def _later(ticks: list[dict[str, Any]], after: int) -> list[dict[str, Any]]:
    return [tick for tick in ticks if tick["window_start_ms"] > after]


def _work_items(ticks: list[dict[str, Any]]) -> list[str | None]:
    return [tick["work_item_id"] for tick in ticks if tick["outcome"] == "fired"]


def _outcomes(ticks: list[dict[str, Any]]) -> set[tuple[str, str]]:
    return {(tick["outcome"], tick["reason"]) for tick in ticks}


async def _until(
    client: Any, name: str, after: int, wanted: set[tuple[str, str]]
) -> list[dict[str, Any]]:
    """The ticks later than ``after``, once one has a ``wanted`` outcome."""
    deadline = time.monotonic() + TICK_DEADLINE_S
    while time.monotonic() < deadline:
        ticks = _later(await _ticks(client, name), after)
        if _outcomes(ticks) & wanted:
            return ticks
        await asyncio.sleep(2.0)
    raise AssertionError(f"schedule {name} reported no {wanted} after {after}")


@pytest.mark.spec("ARBORA-OPS-R022.2.10")
async def test_scheduled_agent_run_fires_pauses_and_reports_over_mcp(
    stack: dict[str, Any],  # noqa: F811
) -> None:
    """A schedule fires one linked task, skips paused windows and judges later ones.

    A window that begins after the pause returned is skipped. One that began earlier may
    be recorded later, by a tick pass that was already running. A window after the resume
    fires, or skips as ``overlap`` while the first task is still open.
    """
    name = f"served-{int(time.time())}"
    _post_op_keyed(
        stack,
        "schedules.create",
        {
            "name": name,
            "task_kind": "association.refresh",
            "spec": {
                "interval": {"every_ms": 1000, "start_ms": int(time.time() * 1000)}
            },
            "period_s": 1,
            "max_run_s": 30,
            "max_tokens": 1000,
        },
    )
    async with await _mcp_session(stack) as client:
        ticks = await _until(client, name, 0, {FIRED})
        assert all(_work_items(ticks))
        _post_op_keyed(stack, "schedules.pause", {"name": name})
        paused_ms = int(time.time() * 1000)
        ticks = await _until(client, name, paused_ms, {PAUSED})
        assert _outcomes(ticks) == {PAUSED}, f"paused at {paused_ms}: {ticks}"
        _post_op_keyed(stack, "schedules.resume", {"name": name})
        last = ticks[-1]["window_start_ms"]
        ticks = await _until(client, name, last, {FIRED, OVERLAP})
        assert _outcomes(ticks) <= {PAUSED, FIRED, OVERLAP}
