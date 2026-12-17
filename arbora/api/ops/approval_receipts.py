"""Confirmation receipts for proposed writes other than orders (ARBORA-OPS-R070.1).

``approvals.receipt.issue`` generalises ``order.proposal.confirm`` (R070). The proposal is
one approval item of the plan flow (an ``action.approval`` lease). A human approver who is
not the proposer, and who holds an approver role of the item, issues the receipt for one
operation and one proposal digest. The receipt digest binds the proposal, the operation
and the approving principal in the R070 64-hex shape (``confirmation_digest``); no new
scheme. The receipt is one engine node keyed by tenant and approval id. It is issued once
per proposal, so a repeat returns the same receipt.

``approvals.receipt.spend`` is the check before the write step. A service executor, for
example the playbook heal execution of ``MEDULLA-DECISION-ENGINE-R704.8``, presents the
receipt and the write runs only when the spend succeeds. The spend moves the node from
``issued`` to ``spent`` by compare and set, so a receipt authorises one execution. A write
with no receipt refuses ``APPROVAL_REQUIRED``; a changed proposal or operation refuses
``PLAN_STALE``; a spent receipt refuses ``PLAN_CONSUMED``. A foreign tenant's receipt
answers like an absent one. Nothing here executes a write or calls a provider.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import msgpack
from pydantic import Field

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import _common
from arbora.api.ops.approvals import caller_roles, read_approval
from arbora.api.ops.engine_calls import (
    engine_send,
    engine_send_as_process,
    node_rows,
)
from arbora.api.ops.finance_orders import confirmation_digest
from arbora.api.registry import (
    AuditClass,
    Composite,
    Confirm,
    Effect,
    Executor,
    Idempotency,
    OpSpec,
    PrincipalRule,
    SubjectRef,
    SubjectSource,
    Verb,
)

SCOPE = "approvals:decide"
SPEND_SCOPE = "agent:decision-write"
_DIGEST = r"^[0-9a-f]{64}$"
_NODE_TYPE = "ApprovalReceipt"


class ReceiptIssueParams(_common.Params):
    approval_id: str = Field(min_length=1, max_length=256)
    operation: str = Field(min_length=1, max_length=256)
    proposal_digest: str = Field(min_length=1, max_length=128)


class ReceiptSpendParams(ReceiptIssueParams):
    receipt_digest: str = Field(pattern=_DIGEST)


class ReceiptResult(_common.Params):
    value: dict[str, Any]


def receipt_node_id(tenant: str, approval_id: str) -> str:
    return f"approval-receipt:{tenant}:{approval_id}"


def _pack(value: Mapping[str, Any]) -> bytes:
    return msgpack.packb(dict(value), use_bin_type=True)


def _binding(node: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "approval_id": node.get("approval_id"),
        "operation": node.get("operation"),
        "proposal_digest": node.get("proposal_digest"),
        "approver": node.get("approver"),
        "tenant_id": node.get("tenant_id"),
    }


def _receipt(node: Mapping[str, Any]) -> dict[str, Any]:
    binding = _binding(node)
    return {**binding, "receipt_digest": confirmation_digest(binding)}


async def _read_node(context: Any, node_id: str) -> dict[str, Any] | None:
    answer = await engine_send(
        context, "GetNodePropertiesBatch", {"node_ids": [node_id]}
    )
    for found, props in node_rows(answer):
        # A foreign tenant's node answers exactly like an absent one.
        if (
            found == node_id
            and props.get("type") == _NODE_TYPE
            and props.get("tenant_id") == str(context.caller.tenant)
        ):
            return props
    return None


def _refuse(code: str, **details: Any) -> OperationRefused:
    return OperationRefused(code, dict(details))


async def _approved_item(context: Any, params: Mapping[str, Any]) -> dict[str, Any]:
    """The approved item for this operation and digest, or the refusal that names why."""
    try:
        _lease, item = await read_approval(context, params["approval_id"])
    except OperationRefused as absent:
        if absent.code in {"NOT_FOUND", "INVALID_ARGUMENT"}:
            raise _refuse("APPROVAL_REQUIRED") from None
        raise
    caller = context.caller
    if not set(item["approver_roles"]) & caller_roles(caller):
        # An item the caller may not approve answers like an absent one.
        raise _refuse("APPROVAL_REQUIRED")
    if item["proposer"] == caller.principal:
        raise _refuse("SELF_APPROVAL")
    state = item["state"]
    if state == "denied":
        raise _refuse("APPROVAL_DENIED")
    if state == "expired":
        raise _refuse("PLAN_EXPIRED")
    if state != "approved":
        raise _refuse("APPROVAL_REQUIRED")
    if (
        item["op"] != params["operation"]
        or item["plan_digest"] != params["proposal_digest"]
    ):
        raise _refuse("PLAN_STALE", reason="proposal_changed")
    return item


async def handle_receipt_issue(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Issue the one receipt of an approved proposal, bound to its approving principal."""
    await _approved_item(context, params)
    tenant = str(context.caller.tenant)
    node_id = receipt_node_id(tenant, params["approval_id"])
    node = {
        "type": _NODE_TYPE,
        "tenant_id": tenant,
        "approval_id": params["approval_id"],
        "operation": params["operation"],
        "proposal_digest": params["proposal_digest"],
        "approver": str(context.caller.principal),
        "state": "issued",
    }
    created = await engine_send_as_process(
        context,
        "CreateNodeIfAbsent",
        {"node_id": node_id, "properties_msgpack": _pack(node)},
    )
    if created is not True:
        held = await _read_node(context, node_id)
        if held is None:
            raise _refuse("UNAVAILABLE", reason="the receipt node is unreadable")
        if (held["operation"], held["proposal_digest"]) != (
            params["operation"],
            params["proposal_digest"],
        ):
            raise _refuse("PLAN_STALE", reason="proposal_changed")
        if held.get("state") == "spent":
            raise _refuse("PLAN_CONSUMED")
        node = held
    return {"value": _receipt(node)}


async def handle_receipt_spend(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The check before the write step: spend the receipt once, or refuse."""
    node_id = receipt_node_id(str(context.caller.tenant), params["approval_id"])
    held = await _read_node(context, node_id)
    if held is None:
        raise _refuse("APPROVAL_REQUIRED")
    if (
        held.get("approval_id") != params["approval_id"]
        or held.get("operation") != params["operation"]
        or held.get("proposal_digest") != params["proposal_digest"]
        or _receipt(held)["receipt_digest"] != params["receipt_digest"]
    ):
        raise _refuse("PLAN_STALE", reason="proposal_changed")
    if held.get("state") != "issued":
        raise _refuse("PLAN_CONSUMED")
    spent = await engine_send_as_process(
        context,
        "CompareAndSetNodeFields",
        {
            "node_id": node_id,
            "conditions_msgpack": _pack({"state": "issued"}),
            "updates_msgpack": _pack({"state": "spent"}),
        },
    )
    if spent is not True:
        raise _refuse("PLAN_CONSUMED")
    return {"value": {**_receipt(held), "state": "spent"}}


def _op(
    op_id: str, summary: str, params: Any, handler: str, **authority: Any
) -> OpSpec:
    return OpSpec(
        id=op_id,
        verb=Verb.ACT,
        summary=summary,
        examples=(summary.lower(),),
        params=params,
        result=ReceiptResult,
        binding=Composite(handler=f"arbora.api.ops.approval_receipts.{handler}"),
        effect=Effect.WRITE,
        executor=Executor.SERVICE,
        subject=SubjectRef(source=SubjectSource.CALLER_TENANT),
        idempotency=Idempotency.KEY_REQUIRED,
        audit=AuditClass.IDENTITY_CHAIN,
        **authority,
    )


def operations() -> tuple[OpSpec, ...]:
    return (
        _op(
            "approvals.receipt.issue",
            "Issue the confirmation receipt of an approved proposed write",
            ReceiptIssueParams,
            "handle_receipt_issue",
            scopes=frozenset({SCOPE}),
            executor_scopes=frozenset({SCOPE}),
            principals=PrincipalRule.HUMAN_UNDELEGATED,
            confirm=Confirm.PLAN,
        ),
        _op(
            "approvals.receipt.spend",
            "Spend a confirmation receipt before a proposed write executes",
            ReceiptSpendParams,
            "handle_receipt_spend",
            scopes=frozenset({SPEND_SCOPE}),
            executor_scopes=frozenset({SPEND_SCOPE}),
            principals=PrincipalRule.SERVICE_ONLY,
            confirm=Confirm.NONE,
        ),
    )


specs = operations

__all__ = [
    "handle_receipt_issue",
    "handle_receipt_spend",
    "operations",
    "receipt_node_id",
    "specs",
]
