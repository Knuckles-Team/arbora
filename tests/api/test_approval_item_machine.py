"""An approval item is one machine whose expiry is an event (ARBORA-OPS-R993.1)."""

from __future__ import annotations

import itertools
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.approvals import (
    APPROVAL_EDGES,
    TERMINALS,
    ApprovalEvent,
    ApprovalState,
    ApprovalTransitionIllegal,
    approval_state,
    handle_approvals_decide,
    settle_expiry,
    transition,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R993.1")

A, E = ApprovalState, ApprovalEvent


@pytest.mark.parametrize(
    ("state", "event", "target"),
    [
        pytest.param(s, e, t, id=f"{s}-{e}-{t}")
        for (s, e), t in APPROVAL_EDGES.items()
    ],
)
def test_legal_edge(state: ApprovalState, event: ApprovalEvent, target: ApprovalState) -> None:
    assert transition(state, event) is target
    assert len(APPROVAL_EDGES) == 3


def test_every_illegal_pair_is_refused() -> None:
    illegal = [p for p in itertools.product(A, E) if p not in APPROVAL_EDGES]
    assert len(illegal) == 9
    for state, event in illegal:
        with pytest.raises(ApprovalTransitionIllegal) as refused:
            transition(state, event)
        assert refused.value.code == "APPROVAL_TRANSITION_ILLEGAL"
        assert refused.value.machine == "approval_item"
        assert (refused.value.from_state, refused.value.event) == (state, event)


class Leases:
    """One approval lease with the engine's compare-and-set on its revision."""

    def __init__(self, status: str = "active", deadline: int = 1_000) -> None:
        self.row: dict[str, Any] = {
            "lease_id": "action_approval:one",
            "kind": "action.approval",
            "status": status,
            "revision": 1,
            "expires_at_ms": deadline,
            "hard_expires_at_ms": deadline,
            "grant": {
                "request_digest": "d" * 64,
                "op_id": "restart.service",
                "proposer": "agent:one",
                "gate_class": "production_qa",
                "approver_roles": ["ops"],
            },
        }
        self.transitions: list[str] = []

    async def get(self, *, tenant: str, lease_id: str) -> Any:
        return dict(self.row)

    async def transition(self, **r: Any) -> dict[str, Any]:
        if r["expected_revision"] != self.row["revision"]:
            return {"outcome": "conflict"}
        self.transitions.append(r["to"])
        self.row.update(status=r["to"], revision=self.row["revision"] + 1)
        return {"outcome": "applied"}


def test_an_unsettled_lapsed_item_reads_expired_without_a_clock_after_settling() -> None:
    leases = Leases()
    assert approval_state(leases.row, 999) is A.PENDING
    assert approval_state(leases.row, 1_000) is A.EXPIRED


@pytest.mark.asyncio
async def test_a_decided_item_never_changes() -> None:
    leases = Leases()
    settled = await settle_expiry(leases, "t1", leases.row, 2_000)
    assert settled["status"] == "expired" and leases.transitions == ["expired"]
    # Later reads need no clock: the stored state is Expired at any time, and a second
    # read writes nothing.
    assert approval_state(settled, 0) is A.EXPIRED
    again = await settle_expiry(leases, "t1", settled, 3_000)
    assert again["status"] == "expired" and leases.transitions == ["expired"]
    # A decision after the expiry is refused and changes nothing.
    ctx = _context(leases)
    with pytest.raises(OperationRefused) as refused:
        await handle_approvals_decide(ctx, _decide("approved"), None)  # type: ignore[arg-type]
    assert refused.value.code == "PLAN_EXPIRED"
    assert leases.transitions == ["expired"]
    # An approved item refuses a later denial.
    decided = Leases(status="consumed")
    with pytest.raises(OperationRefused) as refused:
        await handle_approvals_decide(_context(decided), _decide("denied"), None)  # type: ignore[arg-type]
    assert refused.value.code == "ALREADY_DECIDED" and decided.transitions == []
    assert set(TERMINALS) == {A.APPROVED, A.DENIED, A.EXPIRED}


def _decide(decision: str) -> dict[str, Any]:
    return {
        "approval_id": "action_approval:one",
        "decision": decision,
        "plan_digest": "d" * 64,
        "reason": "reviewed",
    }


def _context(leases: Leases) -> Any:
    from types import SimpleNamespace

    client = SimpleNamespace(control_leases=leases)
    caller = SimpleNamespace(
        tenant="t1", principal="human:bo", roles=("ops",), engine_claims={}
    )
    return SimpleNamespace(
        caller=caller, client=client, services={"now_ms": lambda: 2_000}
    )
