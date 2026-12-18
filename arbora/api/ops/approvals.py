"""The per-tenant approval inbox (ARBORA-OPS-R918.1, R918.3).

Each gated plan is one engine ``action.approval`` control lease (filed when the
pipeline mints the ``plan_ref``, ARBORA-OPS-R918.2). The inbox lists and reads
those leases and ``approvals.decide`` moves one from ``active`` to ``consumed``
(approved) or ``revoked`` (denied) through the engine's lease transition.
Arbora keeps no second store. The decision is bound to the plan digest the
approver reviewed, the proposer can never approve its own item, and a repeated
decision returns the recorded outcome and changes nothing.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Literal

from pydantic import Field

from arbora.access.approval_leases import (
    ACTION_APPROVAL_KIND,
    APPROVAL_ID_PREFIX,
    approval_lease_to_props,
)
from arbora.api.invoke.gate_class import GATE_CLASSES, GateClass
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import Params, build_read_op, build_write_op
from arbora.api.ops.single_operator import single_operator_reauth
from arbora.api.registry import OpSpec, PrincipalRule



class ApprovalState(StrEnum):
    """The closed states of one approval item; all but ``PENDING`` are terminal."""

    PENDING = "pending"
    APPROVED = "approved"
    DENIED = "denied"
    EXPIRED = "expired"


class ApprovalEvent(StrEnum):
    APPROVE = "approve"
    DENY = "deny"
    EXPIRE = "expire"


_A, _E = ApprovalState, ApprovalEvent
#: The three legal edges of the approval item machine (ARBORA-OPS-R993.1). ``approve``
#: also needs the guards of :func:`handle_approvals_decide`: an approver who is not the
#: proposer, holding an approver role, before the deadline.
APPROVAL_EDGES: Mapping[tuple[ApprovalState, ApprovalEvent], ApprovalState] = (
    MappingProxyType(
        {
            (_A.PENDING, _E.APPROVE): _A.APPROVED,
            (_A.PENDING, _E.DENY): _A.DENIED,
            (_A.PENDING, _E.EXPIRE): _A.EXPIRED,
        }
    )
)
INITIAL = _A.PENDING
TERMINALS = (_A.APPROVED, _A.DENIED, _A.EXPIRED)
#: The lease status each state is stored as; ``PENDING`` is the only live one.
_STATUS_OF: Mapping[ApprovalState, str] = MappingProxyType(
    {
        _A.PENDING: "active",
        _A.EXPIRED: "expired",
        _A.APPROVED: "consumed",
        _A.DENIED: "revoked",
    }
)
_EVENT_STATUS: Mapping[ApprovalEvent, str] = MappingProxyType(
    {
        _E.APPROVE: "consumed",
        _E.DENY: "revoked",
        _E.EXPIRE: "expired",
    }
)
_STATE_OF_STATUS: Mapping[str, ApprovalState] = MappingProxyType(
    {status: state for state, status in _STATUS_OF.items()}
)


class ApprovalTransitionIllegal(RuntimeError):
    """An event fired in a state with no edge for it; the item does not change."""

    code = "APPROVAL_TRANSITION_ILLEGAL"
    machine = "approval_item"

    def __init__(self, state: ApprovalState, event: ApprovalEvent) -> None:
        super().__init__(f"{self.code}: {state} --{event}-->")
        self.from_state = state
        self.event = event


def transition(state: ApprovalState, event: ApprovalEvent) -> ApprovalState:
    """The one function that decides every approval item edge."""
    target = APPROVAL_EDGES.get((state, event))
    if target is None:
        raise ApprovalTransitionIllegal(state, event)
    return target


_DECISION_EVENT: Mapping[str, ApprovalEvent] = MappingProxyType(
    {"approved": _E.APPROVE, "denied": _E.DENY}
)
_MAX_PAGES = 16


class ApprovalsListParams(Params):
    gate_class: GateClass | None = None
    state: ApprovalState | None = None
    approver_role: str | None = Field(default=None, min_length=1, max_length=128)
    cursor: str | None = None
    limit: int = Field(default=50, ge=1, le=100)


class ApprovalsListResult(Params):
    items: list[dict[str, Any]]
    next_cursor: str | None = None


class ApprovalsGetParams(Params):
    approval_id: str = Field(min_length=1, max_length=256)


class ApprovalsGetResult(Params):
    item: dict[str, Any]


class ApprovalsDigestParams(Params):
    since_ms: int = Field(default=0, ge=0)


class ApprovalsDigestResult(Params):
    by_class: list[dict[str, Any]]
    cursor_ms: int


class ApprovalsDigestSendResult(ApprovalsDigestResult):
    delivered: int


class ApprovalsDecideParams(Params):
    approval_id: str = Field(min_length=1, max_length=256)
    decision: Literal["approved", "denied"]
    plan_digest: str = Field(min_length=1, max_length=128)
    reason: str = Field(min_length=1, max_length=500)


class ApprovalsDecideResult(Params):
    item: dict[str, Any]
    changed: bool
    #: The sole human operator approved their own proposal after a fresh sign-in.
    single_operator_reauth: bool = False


def _now_ms(context: Any) -> int:
    clock = context.services.get("now_ms")
    return int(clock()) if callable(clock) else int(time.time() * 1000)


def _leases(context: Any) -> Any:
    return context.client.control_leases


def _caller_roles(caller: Any) -> frozenset[str]:
    roles = set(getattr(caller, "roles", None) or ())
    claims = getattr(caller, "engine_claims", None) or {}
    roles.update(claims.get("roles") or ())
    return frozenset(str(role) for role in roles)


def _deadline_ms(lease: Mapping[str, Any]) -> int:
    return min(
        int(lease.get("expires_at_ms", 0) or 0),
        int(lease.get("hard_expires_at_ms", 0) or 0),
    )


def approval_state(lease: Mapping[str, Any], now_ms: int) -> ApprovalState:
    """The machine state of an approval lease.

    A settled lease states its own status. A lease still ``active`` past its deadline
    reads as ``EXPIRED`` until the ``expire`` event is written (see
    :func:`settle_expiry`); a status the machine does not name reads as ``EXPIRED``.
    """
    state = _STATE_OF_STATUS.get(str(lease.get("status", "")), ApprovalState.EXPIRED)
    if state is ApprovalState.PENDING and now_ms >= _deadline_ms(lease):
        return ApprovalState.EXPIRED
    return state


async def settle_expiry(
    leases: Any, tenant: Any, lease: Mapping[str, Any], now_ms: int
) -> Mapping[str, Any]:
    """Write the ``expire`` event once when a read finds the deadline passed.

    Answers the lease as it stands afterwards: the item is stored ``expired``, so later
    reads need no clock. A concurrent decision that won the compare-and-set on the
    revision is read back, never overwritten.
    """
    if (
        str(lease.get("status")) != _STATUS_OF[ApprovalState.PENDING]
        or approval_state(lease, now_ms) is not ApprovalState.EXPIRED
    ):
        return lease
    target = transition(ApprovalState.PENDING, ApprovalEvent.EXPIRE)
    approval_id = str(lease["lease_id"])
    answer = await leases.transition(
        tenant=tenant,
        lease_id=approval_id,
        expected_revision=int(lease["revision"]),
        to=_STATUS_OF[target],
        idempotency_key=f"expire:{approval_id}",
    )
    if answer.get("outcome") == "applied":
        return {**lease, "status": _STATUS_OF[target]}
    return await leases.get(tenant=tenant, lease_id=approval_id)


def _item(lease: Mapping[str, Any], now_ms: int) -> dict[str, Any]:
    props = approval_lease_to_props(lease)
    return {
        "approval_id": props.get("id"),
        "state": approval_state(lease, now_ms).value,
        "op": props.get("op_id"),
        "plan_digest": props.get("request_digest"),
        "proposer": props.get("proposer"),
        "gate_class": props.get("gate_class"),
        "approver_roles": list(props.get("approver_roles") or ()),
        "expires_at_ms": props.get("expires_at_ms"),
    }


def _visible(item: Mapping[str, Any], caller: Any, roles: frozenset[str]) -> bool:
    """An approver sees its items; a proposer sees its own proposals."""
    return item["proposer"] == caller.principal or bool(
        roles & set(item["approver_roles"])
    )


async def _read(context: Any, approval_id: str) -> Mapping[str, Any]:
    if not approval_id.startswith(APPROVAL_ID_PREFIX):
        raise OperationRefused("INVALID_ARGUMENT", {"field": "approval_id"})
    lease = await _leases(context).get(
        tenant=context.caller.tenant, lease_id=approval_id
    )
    if not isinstance(lease, Mapping) or lease.get("kind") != ACTION_APPROVAL_KIND:
        raise OperationRefused("NOT_FOUND", {"approval_id": approval_id})
    return lease


async def read_approval(
    context: Any, approval_id: str
) -> tuple[Mapping[str, Any], dict[str, Any]]:
    """One approval lease of the caller's tenant and its projected item."""
    now_ms = _now_ms(context)
    lease = await settle_expiry(
        _leases(context),
        context.caller.tenant,
        await _read(context, approval_id),
        now_ms,
    )
    return lease, _item(lease, now_ms)


def caller_roles(caller: Any) -> frozenset[str]:
    """The roles a verified caller holds, from its roles and engine claims."""
    return _caller_roles(caller)


def _list_statuses(wanted: ApprovalState | None) -> list[str]:
    """The lease statuses holding items of a state; an unsettled expiry is still ``active``."""
    if wanted is None:
        return ["active", "consumed", "revoked", "expired"]
    stored = _STATUS_OF[wanted]
    return ["active", stored] if wanted == ApprovalState.EXPIRED else [stored]


async def handle_approvals_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Pending, decided and expired items the caller may see, filtered."""
    now_ms = _now_ms(context)
    roles = _caller_roles(context.caller)
    wanted = params.get("state")
    statuses = _list_statuses(wanted)
    items: list[dict[str, Any]] = []
    cursor = params.get("cursor")
    for status in statuses:
        page = await _leases(context).list(
            tenant=context.caller.tenant,
            kind=ACTION_APPROVAL_KIND,
            status=status,
            cursor=cursor if len(statuses) == 1 else None,
            limit=params["limit"],
        )
        cursor = page.get("next_cursor") if len(statuses) == 1 else None
        for lease in page.get("leases") or ():
            item = _item(lease, now_ms)
            if wanted and item["state"] != wanted:
                continue
            if params.get("gate_class") and item["gate_class"] != params["gate_class"]:
                continue
            role = params.get("approver_role")
            if role and role not in item["approver_roles"]:
                continue
            if _visible(item, context.caller, roles):
                items.append(item)
    return {"items": items[: params["limit"]], "next_cursor": cursor}


async def handle_approvals_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """One item; an item the caller may not see answers as an absent one."""
    lease = await _read(context, params["approval_id"])
    item = _item(lease, _now_ms(context))
    if not _visible(item, context.caller, _caller_roles(context.caller)):
        raise OperationRefused("NOT_FOUND", {"approval_id": params["approval_id"]})
    return {"item": item}


async def _digest_counts(
    context: Any, params: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], int]:
    now_ms = _now_ms(context)
    counts: dict[str, dict[str, Any]] = {}
    cursor: str | None = None
    for _ in range(_MAX_PAGES):
        page = await _leases(context).list(
            tenant=context.caller.tenant,
            kind=ACTION_APPROVAL_KIND,
            status="active",
            cursor=cursor,
            limit=100,
        )
        for lease in page.get("leases") or ():
            item = _item(lease, now_ms)
            issued = int(lease.get("issued_at_ms", 0) or 0)
            if item["state"] != "pending" or issued < params["since_ms"]:
                continue
            row = counts.setdefault(
                str(item["gate_class"]),
                {"gate_class": item["gate_class"], "pending": 0, "oldest_age_ms": 0},
            )
            row["pending"] += 1
            row["oldest_age_ms"] = max(row["oldest_age_ms"], now_ms - issued)
        cursor = page.get("next_cursor")
        if not cursor:
            break
    return [counts[name] for name in GATE_CLASSES if name in counts], now_ms


async def handle_approvals_digest(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Pending counts and the oldest age per gate class. A read: no effects."""
    by_class, now_ms = await _digest_counts(context, params)
    return {"by_class": by_class, "cursor_ms": now_ms}


async def handle_approvals_digest_send(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Deliver the digest to the tenant owners through the bound channel.

    With no channel bound the operation refuses UNAVAILABLE before any count is
    read, so nothing is claimed as delivered.
    """
    deliver = context.services.get("approval_digest_delivery")
    if deliver is None:
        raise OperationRefused(
            "UNAVAILABLE", {"reason": "no digest delivery channel is bound"}
        )
    by_class, now_ms = await _digest_counts(context, params)
    return {
        "by_class": by_class,
        "cursor_ms": now_ms,
        "delivered": await deliver(by_class),
    }


def _decision_refusal(
    illegal: ApprovalTransitionIllegal, approval_id: str
) -> OperationRefused:
    """The refusal a decision on a settled item states (the machine refused the edge)."""
    if illegal.from_state is ApprovalState.EXPIRED:
        return OperationRefused("PLAN_EXPIRED", {"approval_id": approval_id})
    return OperationRefused("ALREADY_DECIDED", {"state": illegal.from_state.value})


async def handle_approvals_decide(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Approve or deny one pending item, bound to the reviewed plan digest."""
    now_ms = _now_ms(context)
    lease = await _read(context, params["approval_id"])
    item = _item(lease, now_ms)
    caller = context.caller
    if not set(item["approver_roles"]) & _caller_roles(caller):
        # A foreign or unauthorised item answers exactly like an absent one.
        raise OperationRefused("NOT_FOUND", {"approval_id": params["approval_id"]})
    reauthenticated = False
    if item["proposer"] == caller.principal:
        await single_operator_reauth(context, item)
        reauthenticated = True
    if item["plan_digest"] != params["plan_digest"]:
        raise OperationRefused("PLAN_MISMATCH", {"approval_id": params["approval_id"]})
    event = _DECISION_EVENT[params["decision"]]
    if lease.get("status") == _EVENT_STATUS[event]:
        return {"item": item, "changed": False}
    try:
        target = transition(ApprovalState(item["state"]), event)
    except ApprovalTransitionIllegal as illegal:
        await settle_expiry(_leases(context), caller.tenant, lease, now_ms)
        raise _decision_refusal(illegal, params["approval_id"]) from illegal
    answer = await _leases(context).transition(
        tenant=caller.tenant,
        lease_id=params["approval_id"],
        expected_revision=int(lease["revision"]),
        to=_STATUS_OF[target],
        idempotency_key=f"decide:{params['approval_id']}:{params['decision']}",
    )
    if answer.get("outcome") != "applied":
        raise OperationRefused(
            "REVISION_CONFLICT", {"approval_id": params["approval_id"]}
        )
    return {
        "item": {**item, "state": target.value},
        "changed": True,
        "single_operator_reauth": reauthenticated,
    }


#: Writes the engine replays by the idempotency key the pipeline forwards.
NATIVE_IDEMPOTENCY: Mapping[str, str] = MappingProxyType(
    {
        "approvals.decide": "medulla:LeaseTransition",
    }
)


def operations() -> tuple[OpSpec, ...]:
    return (
        build_read_op(
            op_id="approvals.list",
            summary="List pending, decided and expired approval items",
            examples=("what is waiting for my approval",),
            params=ApprovalsListParams,
            result=ApprovalsListResult,
            handler="arbora.api.ops.approvals.handle_approvals_list",
            scope="approvals:read",
        ),
        build_read_op(
            op_id="approvals.get",
            summary="Show one approval item",
            examples=("show this approval item",),
            params=ApprovalsGetParams,
            result=ApprovalsGetResult,
            handler="arbora.api.ops.approvals.handle_approvals_get",
            scope="approvals:read",
        ),
        build_read_op(
            op_id="approvals.digest",
            summary="Count pending approval items by gate class",
            examples=("how many approvals are waiting",),
            params=ApprovalsDigestParams,
            result=ApprovalsDigestResult,
            handler="arbora.api.ops.approvals.handle_approvals_digest",
            scope="approvals:read",
        ),
        build_write_op(
            op_id="approvals.digest.send",
            summary="Deliver the approvals digest to the tenant owners",
            examples=("send the approvals digest",),
            params=ApprovalsDigestParams,
            result=ApprovalsDigestSendResult,
            handler="arbora.api.ops.approvals.handle_approvals_digest_send",
            scope="approvals:read",
        ),
        build_write_op(
            op_id="approvals.decide",
            summary="Approve or deny one pending approval item",
            examples=("approve this plan",),
            params=ApprovalsDecideParams,
            result=ApprovalsDecideResult,
            handler="arbora.api.ops.approvals.handle_approvals_decide",
            scope="approvals:decide",
            principals=PrincipalRule.HUMAN_UNDELEGATED,
        ),
    )


specs = operations

__all__ = [
    "NATIVE_IDEMPOTENCY",
    "handle_approvals_decide",
    "handle_approvals_digest",
    "handle_approvals_digest_send",
    "handle_approvals_get",
    "handle_approvals_list",
    "APPROVAL_EDGES",
    "ApprovalEvent",
    "ApprovalState",
    "ApprovalTransitionIllegal",
    "approval_state",
    "caller_roles",
    "operations",
    "read_approval",
    "settle_expiry",
    "specs",
    "transition",
]
