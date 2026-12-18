"""A refusal is never a bare UNAVAILABLE (ARBORA-OPS-R867.1)."""

from __future__ import annotations

import asyncio

import pytest

from arbora.api.errors import to_envelope
from arbora.api.invoke.autonomy import REASON_UNAVAILABLE, require_autonomy_clearance
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.task_plan_schema import (
    CAUSE_UNPUBLISHED,
    CAUSE_UNVERIFIED,
    TaskPlanSchemaPins,
    published_pin,
)
from arbora.security.operation_result import OpError

pytestmark = pytest.mark.spec("ARBORA-OPS-R867.1")


def _refusal(pins: TaskPlanSchemaPins | None) -> OpError | None:
    async def ask(op_id: str, tenant: str, irreversible: bool) -> str:
        published_pin(pins, tenant)
        return "allow"

    return asyncio.run(
        require_autonomy_clearance(
            ask,
            op_id="eg.graph.AddNode",
            tenant="tenant-a",
            is_read=False,
            plan_approved=False,
        )
    )


def _details(error: OpError | None) -> dict[str, object]:
    assert error is not None
    _status, envelope = to_envelope(
        error, op="eg.graph.AddNode", request_id="r1", registry_digest="d1"
    )
    assert envelope["error"]["code"] == "UNAVAILABLE"
    return envelope["error"]["details"]


def test_an_unpublished_task_plan_schema_names_itself_in_the_refusal() -> None:
    pins = TaskPlanSchemaPins(
        {
            "component_id": "c",
            "kind": "k",
            "engine_version": "1",
            "available": True,
            "schema_version": "1",
            "content_digest": "sha256:x",
            "body": {},
        }
    )

    assert _details(_refusal(pins)) == {
        "reason": REASON_UNAVAILABLE,
        "cause": CAUSE_UNPUBLISHED,
    }


def test_an_unverified_task_plan_schema_names_itself_in_the_refusal() -> None:
    assert _details(_refusal(None)) == {
        "reason": REASON_UNAVAILABLE,
        "cause": CAUSE_UNVERIFIED,
    }


def test_an_unreadable_verdict_without_a_known_cause_still_carries_its_reason() -> None:
    async def ask(op_id: str, tenant: str, irreversible: bool) -> str:
        raise OperationRefused("UNAVAILABLE", {"reason": "free text with spaces"})

    error = asyncio.run(
        require_autonomy_clearance(
            ask,
            op_id="eg.graph.AddNode",
            tenant="t",
            is_read=False,
            plan_approved=False,
        )
    )

    assert _details(error) == {"reason": REASON_UNAVAILABLE}
