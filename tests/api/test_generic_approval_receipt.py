"""A proposed write executes only with a confirmation receipt (ARBORA-OPS-R070.1).

The engine is a stateful double at the engine boundary; no provider, host or cluster is
called. The receipt binds the proposal, the operation and the approving principal.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.access.approval_decision import principal_fingerprint
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import approval_receipts as receipts
from arbora.api.ops import approvals
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import authorized
from tests.api._lane_double import EngineDouble, context
from tests.api.approval_support import (
    EngineLeases,
    person_context,
)

NOW = 1_000
DIGEST = "d" * 64
APPROVAL = "action_approval:one"
OPERATION = "restart.service"


PEOPLE: dict[str, tuple[str, ...]] = {
    "human:ann": ("ops",),
    "human:bob": ("ops",),
    "human:vic": ("viewer",),
}


def _now() -> int:
    return NOW


class Leases(EngineLeases):
    """Approval leases of the engine, and people who decide them through the inbox."""

    async def put(self, tenant: str, decision: str = "approved", **grant: Any) -> None:
        """One item, decided by Ann through the inbox."""
        self.open(tenant, **grant)
        await self._decide(tenant, decision)

    def open(self, tenant: str, **grant: Any) -> None:
        """One item that waits for a decision."""
        body = {
            "request_digest": DIGEST,
            "op_id": OPERATION,
            "proposer": "agent:one",
            "proposer_kind": "service",
            "gate_class": "production_qa",
            "approver_roles": ["ops"],
            **grant,
        }
        self.rows[APPROVAL] = {
            "tenant": tenant,
            "lease_id": APPROVAL,
            "kind": "action.approval",
            "status": "active",
            "revision": 1,
            "issued_at_ms": NOW - 1,
            "expires_at_ms": NOW + 10_000,
            "hard_expires_at_ms": NOW + 10_000,
            "grant": body,
        }
        self.check.expected.rows[APPROVAL] = dict(body)

    async def _decide(self, tenant: str, decision: str) -> None:
        ann = person_context(self, self.check.host, "human:ann", "ops", tenant=tenant)
        params = {
            "approval_id": APPROVAL,
            "decision": decision,
            "plan_digest": DIGEST,
            "reason": "reviewed",
        }
        await approvals.handle_approvals_decide(ann, params, None)  # type: ignore[arg-type]


class Graph:
    """The three node methods the receipt uses, over one dict."""

    def __init__(self) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}
        self.calls: list[str] = []

    def create(self, params: dict[str, Any]) -> bool:
        self.calls.append("CreateNodeIfAbsent")
        if params["node_id"] in self.nodes:
            return False
        self.nodes[params["node_id"]] = msgpack.unpackb(
            params["properties_msgpack"], raw=False
        )
        return True

    def read(self, params: dict[str, Any]) -> list[Any]:
        return [[i, self.nodes.get(i)] for i in params["node_ids"]]

    def cas(self, params: dict[str, Any]) -> bool:
        self.calls.append("CompareAndSetNodeFields")
        node = self.nodes[params["node_id"]]
        want = msgpack.unpackb(params["conditions_msgpack"], raw=False)
        if any(node.get(k) != v for k, v in want.items()):
            return False
        node.update(msgpack.unpackb(params["updates_msgpack"], raw=False))
        return True


async def stack(
    monkeypatch: pytest.MonkeyPatch,
    people: dict[str, tuple[str, ...]] = PEOPLE,
    **grant: Any,
) -> tuple[Graph, Leases, Any]:
    graph, leases = Graph(), Leases.checked(_now, people)
    client = EngineDouble(
        CreateNodeIfAbsent=graph.create,
        GetNodePropertiesBatch=graph.read,
        CompareAndSetNodeFields=graph.cas,
    )
    client.control_leases = leases  # type: ignore[attr-defined]
    await leases.put("t1", **grant)
    host = leases.check.host
    return (
        graph,
        leases,
        lambda who="human:ann", tenant="t1": _ctx(
            client, monkeypatch, who, tenant, host
        ),
    )


def _ctx(
    client: Any, monkeypatch: pytest.MonkeyPatch, who: str, tenant: str, host: Any
) -> Any:
    ctx = context(client, monkeypatch, tenant=tenant)
    ctx.caller = SimpleNamespace(
        tenant=tenant, principal=who, engine_claims={"principal": who}
    )
    ctx.operation_services = SimpleNamespace(approvals=host)
    ctx.services["now_ms"] = lambda: NOW
    return ctx


PARAMS = {"approval_id": APPROVAL, "operation": OPERATION, "proposal_digest": DIGEST}


async def _issue(ctx: Any, **override: Any) -> dict[str, Any]:
    out = await receipts.handle_receipt_issue(ctx, {**PARAMS, **override}, None)  # type: ignore[arg-type]
    return out["value"]


async def _spend(ctx: Any, receipt: str, **override: Any) -> dict[str, Any]:
    params = {**PARAMS, "receipt_digest": receipt, **override}
    return (await receipts.handle_receipt_spend(ctx, params, None))["value"]  # type: ignore[arg-type]


async def _refusal(coro: Any) -> str:
    with pytest.raises(OperationRefused) as refused:
        await coro
    return refused.value.code


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R070.1")
async def test_a_proposed_heal_executes_only_with_a_receipt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph, _leases, ctx = await stack(monkeypatch)
    executor = lambda: ctx("service:heal-runner")  # noqa: E731
    # No receipt yet: the write step is refused and nothing is spent.
    assert await _refusal(_spend(executor(), "a" * 64)) == "APPROVAL_REQUIRED"
    receipt = await _issue(ctx())
    assert receipt["approver"] == "human:ann"
    assert (receipt["approval_id"], receipt["operation"]) == (APPROVAL, OPERATION)
    assert receipt["proposal_digest"] == DIGEST and len(receipt["receipt_digest"]) == 64
    # A repeat issue returns the same receipt (one proposal carries one receipt), and only
    # the person who approved takes it.
    assert await _issue(ctx()) == receipt
    assert await _refusal(_issue(ctx("human:bob"))) == "APPROVAL_REQUIRED"
    spent = await _spend(executor(), receipt["receipt_digest"])
    assert spent["state"] == "spent"
    # Single use: the second execution is refused.
    assert (
        await _refusal(_spend(executor(), receipt["receipt_digest"])) == "PLAN_CONSUMED"
    )
    assert await _refusal(_issue(ctx())) == "PLAN_CONSUMED"


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R070.1")
async def test_a_missing_or_unapproved_proposal_issues_no_receipt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph, leases, ctx = await stack(monkeypatch)
    assert (
        await _refusal(_issue(ctx(), approval_id="action_approval:none"))
        == "APPROVAL_REQUIRED"
    )
    assert await _refusal(_issue(ctx(), approval_id="plain")) == "APPROVAL_REQUIRED"
    leases.open("t1")
    assert await _refusal(_issue(ctx())) == "APPROVAL_REQUIRED"
    await leases.put("t1", "denied")
    assert await _refusal(_issue(ctx())) == "APPROVAL_DENIED"
    await leases.put("t1")
    assert await _refusal(_issue(ctx("human:vic"))) == "APPROVAL_REQUIRED"
    assert graph.nodes == {}


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R070.1")
async def test_a_changed_proposal_or_operation_is_stale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph, _leases, ctx = await stack(monkeypatch)
    assert await _refusal(_issue(ctx(), proposal_digest="e" * 64)) == "PLAN_STALE"
    assert await _refusal(_issue(ctx(), operation="delete.volume")) == "PLAN_STALE"
    assert graph.nodes == {}
    receipt = await _issue(ctx())
    runner = ctx("service:heal-runner")
    for override in ({"proposal_digest": "e" * 64}, {"operation": "delete.volume"}):
        assert (
            await _refusal(_spend(runner, receipt["receipt_digest"], **override))
            == "PLAN_STALE"
        )
    assert await _refusal(_spend(runner, "b" * 64)) == "PLAN_STALE"
    # None of the stale attempts spent the receipt.
    assert (await _spend(runner, receipt["receipt_digest"]))["state"] == "spent"


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R070.1")
async def test_a_receipt_does_not_cross_tenants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph, leases, ctx = await stack(monkeypatch)
    receipt = await _issue(ctx())
    assert (
        await _refusal(_spend(ctx("service:x", "t2"), receipt["receipt_digest"]))
        == "APPROVAL_REQUIRED"
    )
    # A foreign tenant cannot issue for the other tenant's proposal either.
    assert await _refusal(_issue(ctx("human:eve", "t2"))) == "APPROVAL_REQUIRED"
    assert graph.nodes[receipts.receipt_node_id("t1", APPROVAL)]["state"] == "issued"


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R070.1")
async def test_the_proposer_cannot_approve_its_own_proposal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph, _leases, ctx = await stack(monkeypatch)
    assert await _refusal(_issue(ctx("agent:one"))) == "APPROVAL_REQUIRED"
    # The only approver may approve an own plan in person; a receipt needs another person.
    alone: dict[str, tuple[str, ...]] = {"human:ann": ("ops",)}
    graph, _leases, ctx = await stack(
        monkeypatch, alone, proposer="human:ann", proposer_kind="human"
    )
    assert await _refusal(_issue(ctx())) == "SELF_APPROVAL"
    assert graph.nodes == {}


@pytest.mark.spec("ARBORA-OPS-R070.1")
def test_only_a_human_issues_and_only_a_service_spends() -> None:
    registry = get_registry()
    issue, spend = (
        registry.get("approvals.receipt.issue"),
        registry.get("approvals.receipt.spend"),
    )
    assert issue is not None and spend is not None

    def caller(kind: str, op: Any, delegated: bool = False) -> Any:
        return SimpleNamespace(
            principal_kind=kind,
            delegated=delegated,
            own_process=False,
            effective_scopes=op.scopes,
            principal="p",
            tenant="t",
            policy_revision="r",
            credential_kind="k",
        )

    allow = lambda *_: True  # noqa: E731
    assert authorized(issue, caller("human", issue), policy=allow)
    assert not authorized(issue, caller("service", issue), policy=allow)
    assert not authorized(issue, caller("human", issue, delegated=True), policy=allow)
    assert authorized(spend, caller("service", spend), policy=allow)
    assert not authorized(spend, caller("human", spend), policy=allow)


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.15")
async def test_a_closed_item_without_a_recorded_decision_issues_no_receipt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph, leases, ctx = await stack(monkeypatch)
    leases.open("t1")
    leases.rows[APPROVAL].update(
        status="consumed",
        revision=2,
        decided_by=principal_fingerprint("human:bob"),
        updated_at_ms=NOW,
    )
    assert await _refusal(_issue(ctx("human:bob"))) == "APPROVAL_REQUIRED"
    assert graph.nodes == {}
