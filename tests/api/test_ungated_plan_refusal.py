"""A plan with no approval gate runs only when it cannot lose data or move money (ARBORA-OPS-R070.1)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from arbora.api.invoke.plan import EgPlanStore, PlanBinding


def _binding(op_id: str, effect: str) -> PlanBinding:
    return PlanBinding(op_id, "d", "p", "t", "r", "g", effect, "plan")


def _store() -> EgPlanStore:
    return EgPlanStore(
        SimpleNamespace(control_leases=SimpleNamespace()), lease_kind="arbora.plan"
    )


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R070.1")
@pytest.mark.parametrize(
    ("op_id", "effect", "code"),
    [
        ("fleet.call", "destructive", "APPROVAL_REQUIRED"),
        ("fleet.call", "admin", "APPROVAL_REQUIRED"),
        ("orders.change", "write", "APPROVAL_REQUIRED"),
        ("market.order.confirm", "write", "APPROVAL_REQUIRED"),
        ("wallet.operate", "write", "APPROVAL_REQUIRED"),
        ("fleet.call", "write", None),
        ("inventory.build", "read", None),
    ],
)
async def test_no_gate_refuses_irreversible_loss_and_money_only(
    op_id: str, effect: str, code: str | None
) -> None:
    lease = {"grant": {"gate_source": "none"}}
    refusal = await _store()._approval_refusal(
        "plan-1", lease, _binding(op_id, effect), 1
    )
    assert (refusal.code if refusal else None) == code
