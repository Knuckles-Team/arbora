"""A preview states the exact resubmit call and its expiry (ARBORA-FLEET-R092.4)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from arbora.api.mcp.verbs import dispatch_verb
from arbora.api.registry import Verb
from tests.api.test_mcp_verbs import Registry, _op, _op_result, _projection


@pytest.mark.spec("ARBORA-FLEET-R092.4")
def test_preview_carries_resubmit_with_plan_ref_and_expiry() -> None:
    async def invoke(*_a: Any, **_k: Any) -> Any:
        return _op_result(
            code="CONFIRMATION_REQUIRED",
            details={
                "plan_ref": "bound-plan",
                "op": "things.update",
                "effect": "write",
                "expires_at_ms": 1234,
            },
        )

    registry = Registry(_op("things.update", Verb.WRITE, "write"))
    shown = asyncio.run(
        dispatch_verb(
            "write",
            _projection(registry, invoke=invoke),
            op="things.update",
            params={"value": "new"},
        )
    )
    plan = shown["meta"]["plan"]
    assert plan["expires_at_ms"] == 1234
    assert plan["resubmit"] == {
        "tool": "write",
        "arguments": {
            "op": "things.update",
            "params": {"value": "new"},
            "plan_ref": "bound-plan",
            "execute": True,
        },
    }
