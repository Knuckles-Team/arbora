"""Arbora verifies a call-bound approval proof from its receipt (SCION-CONNECTOR-CONTROL-R944.1)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.ops.effect_approval import ReceiptApprovalVerifier
from tests.api.test_generic_approval_receipt import (
    APPROVAL,
    DIGEST,
    OPERATION,
    _issue,
    stack,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R993.2")


def _proof(evidence: str, **change: Any) -> Any:
    fields = {
        "approval_id": APPROVAL,
        "tool": OPERATION,
        "digest": DIGEST,
        "caller": "service:run-a",
        "evidence": evidence,
        **change,
    }
    return SimpleNamespace(**fields)


@pytest.mark.asyncio
async def test_the_receipt_is_the_evidence_and_it_spends_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _graph, _leases, ctx = stack(monkeypatch)
    evidence = (await _issue(ctx("human:ann")))["receipt_digest"]
    verifier = ReceiptApprovalVerifier(lambda: ctx("service:run-a"))
    assert await verifier.verify(_proof(evidence)) == "human:ann"
    assert await verifier.spend(APPROVAL) is True
    assert await verifier.spend(APPROVAL) is False
    # A spent approval is no longer genuine evidence.
    assert await verifier.verify(_proof(evidence)) is None


@pytest.mark.asyncio
async def test_a_proof_for_another_call_or_tenant_is_not_genuine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _graph, _leases, ctx = stack(monkeypatch)
    evidence = (await _issue(ctx("human:ann")))["receipt_digest"]
    verifier = ReceiptApprovalVerifier(lambda: ctx("service:run-a"))
    assert await verifier.verify(_proof(evidence, digest="e" * 64)) is None
    assert await verifier.verify(_proof(evidence, tool="other.tool")) is None
    assert await verifier.verify(_proof("0" * 64)) is None
    assert await verifier.verify(_proof(evidence, approval_id="action_approval:x")) is None
    foreign = ReceiptApprovalVerifier(lambda: ctx("service:run-a", tenant="t2"))
    assert await foreign.verify(_proof(evidence)) is None
    assert await foreign.spend(APPROVAL) is False
