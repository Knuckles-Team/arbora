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
from enum import StrEnum
from types import MappingProxyType
from typing import Any, NoReturn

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


class ReceiptState(StrEnum):
    """The closed states of one receipt; a receipt that does not exist has no state."""

    ISSUED = "issued"
    SPENT = "spent"


class ReceiptEvent(StrEnum):
    ISSUE = "issue"
    SPEND = "spend"


_S, _V = ReceiptState, ReceiptEvent
#: The three legal edges of the receipt machine (ARBORA-OPS-R993); ``None`` is the absent
#: node. ``issue`` also needs the four guards of :func:`_approved_item`; ``spend`` needs the
#: digest of the stored binding and a node of the caller's tenant.
RECEIPT_EDGES: Mapping[tuple[ReceiptState | None, ReceiptEvent], ReceiptState] = (
    MappingProxyType(
        {
            (None, _V.ISSUE): _S.ISSUED,
            (_S.ISSUED, _V.SPEND): _S.SPENT,
            (_S.ISSUED, _V.ISSUE): _S.ISSUED,
        }
    )
)
TERMINALS = (_S.SPENT,)


class ReceiptTransitionIllegal(RuntimeError):
    """An event fired in a state with no edge for it; the receipt does not change."""

    code = "RECEIPT_TRANSITION_ILLEGAL"
    machine = "approval_receipt"

    def __init__(self, state: ReceiptState | None, event: ReceiptEvent) -> None:
        super().__init__(f"{self.code}: {state} --{event}-->")
        self.from_state = state
        self.event = event


def transition(state: ReceiptState | None, event: ReceiptEvent) -> ReceiptState:
    """The one function that decides every receipt edge."""
    target = RECEIPT_EDGES.get((state, event))
    if target is None:
        raise ReceiptTransitionIllegal(state, event)
    return target


def _fire(state: ReceiptState | None, event: ReceiptEvent) -> ReceiptState:
    """The next state, or the refusal the illegal pair states."""
    try:
        return transition(state, event)
    except ReceiptTransitionIllegal as illegal:
        if state is None:
            raise _refuse("APPROVAL_REQUIRED") from illegal
        if state is _S.SPENT:
            raise _refuse("PLAN_CONSUMED") from illegal
        raise


def _refuse_absent_spend() -> NoReturn:
    """A spend of a receipt that does not exist: the table has no edge, so it refuses."""
    _fire(None, _V.SPEND)
    raise _refuse("APPROVAL_REQUIRED")


def _stored_state(node: Mapping[str, Any] | None) -> ReceiptState | None:
    """The machine state of a stored node; a state the machine does not name reads spent."""
    if node is None:
        return None
    try:
        return ReceiptState(node.get("state"))
    except ValueError:
        return _S.SPENT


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


def _issued_node(context: Any, params: Mapping[str, Any], state: ReceiptState) -> dict:
    return {
        "type": _NODE_TYPE,
        "tenant_id": str(context.caller.tenant),
        "approval_id": params["approval_id"],
        "operation": params["operation"],
        "proposal_digest": params["proposal_digest"],
        "approver": str(context.caller.principal),
        "state": state.value,
    }


def _same_binding(held: Mapping[str, Any], params: Mapping[str, Any]) -> bool:
    return (held["operation"], held["proposal_digest"]) == (
        params["operation"],
        params["proposal_digest"],
    )


async def _repeated_issue(
    context: Any, node_id: str, params: Mapping[str, Any]
) -> dict[str, Any]:
    """A second issue of the same approval: the held receipt, or the refusal that names why."""
    held = await _read_node(context, node_id)
    if held is None:
        raise _refuse("UNAVAILABLE", reason="the receipt node is unreadable")
    if not _same_binding(held, params):
        raise _refuse("PLAN_STALE", reason="proposal_changed")
    _fire(_stored_state(held), _V.ISSUE)
    return {"value": _receipt(held)}


async def handle_receipt_issue(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Issue the one receipt of an approved proposal, bound to its approving principal."""
    await _approved_item(context, params)
    node_id = receipt_node_id(str(context.caller.tenant), params["approval_id"])
    node = _issued_node(context, params, _fire(None, _V.ISSUE))
    created = await engine_send_as_process(
        context,
        "CreateNodeIfAbsent",
        {"node_id": node_id, "properties_msgpack": _pack(node)},
    )
    if created is not True:
        return await _repeated_issue(context, node_id, params)
    return {"value": _receipt(node)}


async def handle_receipt_spend(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """The check before the write step: spend the receipt once, or refuse."""
    node_id = receipt_node_id(str(context.caller.tenant), params["approval_id"])
    held = await _read_node(context, node_id)
    if held is None:
        _refuse_absent_spend()
    state = _stored_state(held)
    if (
        held.get("approval_id") != params["approval_id"]
        or not _same_binding(held, params)
        or _receipt(held)["receipt_digest"] != params["receipt_digest"]
    ):
        raise _refuse("PLAN_STALE", reason="proposal_changed")
    target = _fire(state, _V.SPEND)
    spent = await engine_send_as_process(
        context,
        "CompareAndSetNodeFields",
        {
            "node_id": node_id,
            "conditions_msgpack": _pack({"state": _S.ISSUED.value}),
            "updates_msgpack": _pack({"state": target.value}),
        },
    )
    if spent is not True:
        raise _refuse("PLAN_CONSUMED")
    return {"value": {**_receipt(held), "state": target.value}}


async def receipt_approver(
    context: Any, approval_id: str, operation: str, digest: str, evidence: str
) -> str | None:
    """The principal that approved, when the stored receipt is issued and is, for exactly
    this binding, the evidence; ``None`` otherwise."""
    held = await _read_node(
        context, receipt_node_id(str(context.caller.tenant), approval_id)
    )
    if (
        held is None
        or _stored_state(held) is not _S.ISSUED
        or held.get("approval_id") != approval_id
        or (held.get("operation"), held.get("proposal_digest")) != (operation, digest)
        or _receipt(held)["receipt_digest"] != evidence
    ):
        return None
    approver = held.get("approver")
    return str(approver) if approver else None


async def spend_receipt(context: Any, approval_id: str) -> bool:
    """Spend the receipt of an approval once; ``False`` when absent or already spent."""
    node_id = receipt_node_id(str(context.caller.tenant), approval_id)
    state = _stored_state(await _read_node(context, node_id))
    try:
        target = transition(state, _V.SPEND)
    except ReceiptTransitionIllegal:
        return False
    return (
        await engine_send_as_process(
            context,
            "CompareAndSetNodeFields",
            {
                "node_id": node_id,
                "conditions_msgpack": _pack({"state": _S.ISSUED.value}),
                "updates_msgpack": _pack({"state": target.value}),
            },
        )
        is True
    )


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
