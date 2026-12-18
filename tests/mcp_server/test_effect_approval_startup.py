"""The host installs arbora's verifier for effect-gated connector calls (ARBORA-OPS-R993.2).

The connector library's real approval port is driven here; only the engine is a double.
"""

from __future__ import annotations

import sys
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from scion_sdk.mcp import approval

from arbora.api.invoke.request_binding import bind_request
from arbora.mcp_server.effect_approval_startup import (
    EffectApprovalVerifierUnavailable,
    effect_approval_startup,
)
from tests.api.test_generic_approval_receipt import (
    APPROVAL,
    OPERATION,
    PARAMS,
    stack,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R993.2")

ARGUMENTS = {"service": "web", "replicas": 3}


@pytest.fixture(autouse=True)
def _restore_port() -> Any:
    held = approval.approval_verifier()
    yield
    approval.set_approval_verifier(held)


async def _reference(evidence: str, **change: Any) -> str:
    proof = approval.ApprovalProof(
        approval_id=APPROVAL,
        tool=OPERATION,
        digest=approval.call_digest(OPERATION, ARGUMENTS),
        caller="service:run-a",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        evidence=evidence,
    )
    return proof.model_copy(update=change).model_dump_json()


async def _redeem(reference: str, **change: Any) -> Any:
    call = {
        "tool": OPERATION,
        "arguments": ARGUMENTS,
        "caller": "service:run-a",
        "now": datetime.now(UTC),
        **change,
    }
    return await approval.redeem(reference, **call)


async def _approved(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, str]:
    _graph, leases, ctx = stack(monkeypatch)
    digest = approval.call_digest(OPERATION, ARGUMENTS)
    leases.put("t1", request_digest=digest)
    params = {**PARAMS, "proposal_digest": digest}
    from arbora.api.ops import approval_receipts as receipts

    issued = await receipts.handle_receipt_issue(ctx("human:ann"), params, None)  # type: ignore[arg-type]
    return ctx, issued["value"]["receipt_digest"]


@pytest.mark.asyncio
async def test_the_real_port_redeems_a_receipt_once_for_the_serving_tenant(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, evidence = await _approved(monkeypatch)
    await effect_approval_startup()()
    reference = await _reference(evidence)
    with bind_request(ctx("service:run-a")):
        redeemed = await _redeem(reference)
        # The library hands back the principal that approved: the receipt's approver.
        assert redeemed.state is approval.ApprovalState.SPENT
        assert redeemed.approver == "human:ann"
        with pytest.raises(approval.ApprovalRefused) as spent:
            await _redeem(reference)
    assert spent.value.code == "approval_unbound"


@pytest.mark.asyncio
async def test_a_proof_names_no_tenant_the_verified_request_does(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, evidence = await _approved(monkeypatch)
    await effect_approval_startup()()
    reference = await _reference(evidence)
    with bind_request(ctx("service:run-a", tenant="t2")):
        with pytest.raises(approval.ApprovalRefused) as foreign:
            await _redeem(reference)
    assert foreign.value.code == "approval_unbound"
    # Another call's arguments are refused by the library before the port is asked.
    with bind_request(ctx("service:run-a")):
        with pytest.raises(approval.ApprovalRefused) as other:
            await _redeem(reference, arguments={"service": "db", "replicas": 3})
    assert other.value.code == "approval_unbound"


@pytest.mark.asyncio
async def test_a_host_without_the_library_port_refuses_to_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "scion_sdk.mcp.approval", None)
    monkeypatch.delattr("scion_sdk.mcp.approval", raising=False)
    with pytest.raises(EffectApprovalVerifierUnavailable) as refused:
        await effect_approval_startup()()
    assert "scion-sdk" in str(refused.value)


@pytest.mark.asyncio
async def test_the_approver_of_a_call_cannot_be_its_caller(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, evidence = await _approved(monkeypatch)
    await effect_approval_startup()()
    proof = await _reference(evidence, caller="human:ann")
    with bind_request(ctx("service:run-a")):
        with pytest.raises(approval.ApprovalRefused) as own:
            await _redeem(proof, caller="human:ann")
    assert own.value.code == "approval_self_approved"
