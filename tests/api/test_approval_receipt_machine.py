"""A confirmation receipt is one machine, written only by the process identity (ARBORA-OPS-R993)."""

from __future__ import annotations

import asyncio
import itertools
from typing import Any

import pytest

from arbora.api.ops import approval_receipts as receipts
from arbora.api.ops.approval_receipts import (
    RECEIPT_EDGES,
    ReceiptEvent,
    ReceiptState,
    ReceiptTransitionIllegal,
    transition,
)
from tests.api.test_generic_approval_receipt import (
    _issue,
    _refusal,
    _spend,
    stack,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R993")

S, V = ReceiptState, ReceiptEvent


@pytest.mark.parametrize(
    ("state", "event", "target"),
    [
        pytest.param(state, event, target, id=f"{state}-{event}-{target}")
        for (state, event), target in RECEIPT_EDGES.items()
    ],
)
def test_legal_edge(
    state: ReceiptState | None, event: ReceiptEvent, target: ReceiptState
) -> None:
    assert transition(state, event) is target
    assert len(RECEIPT_EDGES) == 3


def test_every_illegal_pair_is_refused() -> None:
    illegal = [
        pair
        for pair in itertools.product((None, *S), V)
        if pair not in RECEIPT_EDGES
    ]
    assert len(illegal) == 3
    assert (S.SPENT, V.SPEND) in illegal and (None, V.SPEND) in illegal
    for state, event in illegal:
        with pytest.raises(ReceiptTransitionIllegal) as refused:
            transition(state, event)
        assert refused.value.code == "RECEIPT_TRANSITION_ILLEGAL"
        assert refused.value.machine == "approval_receipt"
        assert (refused.value.from_state, refused.value.event) == (state, event)
    # Spent is terminal: no edge leaves it.
    assert all(state is not S.SPENT for state, _ in RECEIPT_EDGES)


@pytest.mark.asyncio
async def test_two_concurrent_spends_succeed_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph, _leases, ctx = stack(monkeypatch)
    receipt = (await _issue(ctx("human:ann")))["receipt_digest"]
    results = await asyncio.gather(
        _spend(ctx("service:run-a"), receipt),
        _spend(ctx("service:run-b"), receipt),
        return_exceptions=True,
    )
    spent = [r for r in results if isinstance(r, dict)]
    refused = [r for r in results if not isinstance(r, dict)]
    assert len(spent) == 1 and spent[0]["state"] == "spent"
    assert [getattr(r, "code", None) for r in refused] == ["PLAN_CONSUMED"]
    assert [n["state"] for n in graph.nodes.values()] == ["spent"]


@pytest.mark.asyncio
async def test_a_spent_receipt_is_not_issued_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _graph, _leases, ctx = stack(monkeypatch)
    receipt = (await _issue(ctx("human:ann")))["receipt_digest"]
    await _spend(ctx("service:run-a"), receipt)
    assert await _refusal(_issue(ctx("human:ann"))) == "PLAN_CONSUMED"
    assert await _refusal(_spend(ctx("service:run-a"), receipt)) == "PLAN_CONSUMED"


@pytest.mark.asyncio
async def test_a_caller_identity_cannot_write_a_receipt_node(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph, _leases, ctx = stack(monkeypatch)
    by_process: list[str] = []
    original: Any = receipts.engine_send_as_process

    async def spy(context: Any, method: str, params: dict[str, Any]) -> Any:
        by_process.append(method)
        return await original(context, method, params)

    monkeypatch.setattr(receipts, "engine_send_as_process", spy)
    receipt = (await _issue(ctx("human:ann")))["receipt_digest"]
    await _spend(ctx("service:run-a"), receipt)
    # Every node write the engine saw went through the process identity's door.
    assert by_process == ["CreateNodeIfAbsent", "CompareAndSetNodeFields"]
    assert graph.calls == by_process
    # A foreign tenant's receipt answers as absent.
    foreign = _spend(ctx("service:run-a", tenant="t2"), receipt)
    assert await _refusal(foreign) == "APPROVAL_REQUIRED"
