"""A restart past the receipt age bound still serves the catalog, on a real engine.

The bound is the production one in kind (``ARBORA_MCP_RESOURCES_RECEIPT_MAX_AGE_MS``, never
relaxed in the product); the test sets its smallest legal value so a restart can be made
past it in under a minute. The engine issues no receipt for an unchanged pack, so arbora attests
the pack again (ARBORA-FLEET-R027.10) and the publication gate keeps its bound.
"""

from __future__ import annotations

import asyncio
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from tests import test_real_boot as real_boot
from tests.test_real_boot import (  # noqa: F401
    _booted_stack,
    _mcp_session,
    pytestmark,
)
from tests.test_real_boot_external import _intent, _payload, _registry_bound

BOUND_MS = 20_000


@pytest.fixture(scope="module")
def stack() -> Iterator[dict[str, Any]]:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(real_boot, "BOOT_TIMEOUT_S", 480.0)
        with _booted_stack(
            extra_env={"ARBORA_MCP_RESOURCES_RECEIPT_MAX_AGE_MS": str(BOUND_MS)},
            # The reading right of the operation that says whether the catalog converged.
            extra_token_roles=("agent:pack-read",),
            private_root=Path(tempfile.gettempdir()),
        ) as booted:
            asyncio.run(_registry_bound(booted))
            yield booted


async def _converged(stack: dict[str, Any]) -> list[Any]:
    deadline = time.monotonic() + 180.0
    last: Any = None
    while time.monotonic() < deadline:
        async with await _mcp_session(stack) as client:
            answer = await _intent(client, "ask", "fleet.catalog.convergence", {})
        last = answer
        if answer.get("ok"):
            last = _payload(answer).get("replicas", [])
            if last and all(row.get("state") == "converged" for row in last):
                return last
        await asyncio.sleep(2.0)
    raise AssertionError(f"the catalog never converged: {last}\n{stack['logs']()}")


@pytest.mark.spec("ARBORA-FLEET-R027.10")
async def test_a_restart_past_the_receipt_age_bound_still_serves_the_catalog(
    stack: dict[str, Any],
) -> None:
    await _converged(stack)
    await asyncio.sleep(BOUND_MS / 1000 + 5)  # the first receipt is now past the bound
    await asyncio.to_thread(stack["restart_arbora"])
    await _registry_bound(stack)
    assert await _converged(stack)
