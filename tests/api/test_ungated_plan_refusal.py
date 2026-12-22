"""A plan with no approval gate runs only when it cannot lose data or move money (ARBORA-OPS-R070.1)."""

from __future__ import annotations

import pytest

from arbora.api.invoke.gate_class import GateResolution
from arbora.api.invoke.plan import PlanBinding, _gate_refusal


def _binding(op_id: str, effect: str) -> PlanBinding:
    return PlanBinding(op_id, "d", "p", "t", "r", "g", effect, "plan")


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
def test_no_gate_refuses_irreversible_loss_and_money_only(
    op_id: str, effect: str, code: str | None
) -> None:
    binding = _binding(op_id, effect)
    gate = GateResolution("production_qa", ("operator",), 600_000, "none")
    grant = {**binding.as_grant(), **gate.as_grant()}
    refusal = _gate_refusal(grant, binding, gate)
    assert (refusal.code if refusal else None) == code
