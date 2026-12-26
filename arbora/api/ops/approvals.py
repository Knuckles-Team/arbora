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

import asyncio
import json
import logging
import time
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Literal

from pydantic import ConfigDict, Field

from arbora.access.approval_decision import AUTO_APPROVED, ApprovalRefusal
from arbora.access.approval_leases import (
    ACTION_APPROVAL_KIND,
    APPROVAL_ID_PREFIX,
    approval_lease_to_props,
)
from arbora.api.invoke.action_class import shown_class
from arbora.api.invoke.attempts import key_of_attempt
from arbora.api.invoke.attended import own_factor
from arbora.api.invoke.gate_class import GATE_CLASSES, GateClass
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.steps import LOCAL_PAGE
from arbora.api.ops._common import Params, build_read_op, build_write_op
from arbora.api.ops.approval_content import (
    ApprovalCall,
    AskedBy,
    call_of,
    circumstances,
)
from arbora.api.ops.approval_host import (
    Approvals,
    acts_as_person,
    approvals_of,
    refused,
)
from arbora.api.ops.approval_pages import ApprovalPages
from arbora.api.registry import OpSpec, PrincipalRule
from arbora.core.all_pages import all_pages
from arbora.run_origin import acts_in_run

logger = logging.getLogger(__name__)

State = Literal["pending", "approved", "denied", "expired"]
#: How many items of one page are checked at once.
_CHECKS = 8
_STATUS_OF: Mapping[str, str] = MappingProxyType(
    {
        "pending": "active",
        "expired": "active",
        "approved": "consumed",
        "denied": "revoked",
    }
)
_DECISION_STATUS: Mapping[str, str] = MappingProxyType(
    {"approved": "consumed", "denied": "revoked"}
)
_STATE_OF_STATUS: Mapping[str, str] = MappingProxyType(
    {"consumed": "approved", "revoked": "denied"}
)


class ApprovalsListParams(Params):
    gate_class: GateClass | None = None
    state: State | None = None
    approver_role: str | None = Field(default=None, min_length=1, max_length=128)
    cursor: str | None = None
    limit: int = Field(default=50, ge=1, le=100)


class ApprovalItem(Params):
    """One approval item; ``call`` and ``request`` only for who may decide about it."""

    model_config = ConfigDict(extra="allow")

    approval_id: str
    state: Literal[
        "pending", "approved", "denied", "expired", "not_verifiable", "auto_approved"
    ]
    op: str | None = None
    #: What an approval is bound to; ``approvals.decide`` takes the one that was shown.
    plan_digest: str | None = None
    call: ApprovalCall | None = None
    asked_by: AskedBy
    asked_at_ms: int | None = None
    expires_at_ms: int | None = None
    why_asked: str
    approvers_needed: int


class DecisionAnswer(Params):
    """Whether the caller could take this decision now, and if not what to do."""

    allowed: bool
    code: str | None = None
    reason: str | None = None
    next_step: str | None = None
    #: The page on which a sign-in lets the person approve (R918.12.3).
    console_url: str | None = None


class DecideAnswers(Params):
    approve: DecisionAnswer
    deny: DecisionAnswer


class ApprovalDetail(ApprovalItem):
    decide: DecideAnswers


class ApprovalsListResult(Params):
    items: list[ApprovalItem]
    next_cursor: str | None = None
    #: What arbora approved in the caller's place, the newest first (R918.29).
    auto_approved: list[dict[str, Any]] | None = None
    #: Why that part is missing, when it could not be read.
    auto_approved_note: str | None = None


class ApprovalsBypassResult(Params):
    """Whether arbora approves in a person's place (R918.29); a host command sets it."""

    on: bool
    since_ms: int | None = None
    until_ms: int | None = None
    #: The one person for whom it is on.
    person: str | None = None


class ApprovalsGetParams(Params):
    approval_id: str = Field(min_length=1, max_length=256)


class ApprovalsGetResult(Params):
    item: ApprovalDetail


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


def _state(lease: Mapping[str, Any], now_ms: int) -> str:
    status = str(lease.get("status", ""))
    if status in _STATE_OF_STATUS:
        return _STATE_OF_STATUS[status]
    deadline = min(
        int(lease.get("expires_at_ms", 0) or 0),
        int(lease.get("hard_expires_at_ms", 0) or 0),
    )
    return "expired" if status != "active" or now_ms >= deadline else "pending"


def _judged_class(props: Mapping[str, Any]) -> Any:
    """What the approval decides about: the called tool of a connector call (R867.4)."""
    return shown_class(str(props.get("gate_subject") or props.get("op_id", "")))


def _says_money(lease: Mapping[str, Any]) -> bool:
    return (lease.get("grant") or {}).get("pays") == "yes"


def _item(lease: Mapping[str, Any], now_ms: int) -> dict[str, Any]:
    props = approval_lease_to_props(lease)
    return {
        "approval_id": props.get("id"),
        "state": _state(lease, now_ms),
        "op": props.get("op_id"),
        "action_class": _judged_class(props),
        "plan_digest": props.get("request_digest"),
        "proposer": props.get("proposer"),
        "asked_over": props.get("asked_over"),
        "gate_class": props.get("gate_class"),
        # ``builtin``: no stored rule covers the called tool.
        "gate_source": props.get("gate_source"),
        # The call pays; an item that says nothing about it is no call of a plan.
        "money": _says_money(lease),
        "approver_roles": list(props.get("approver_roles") or ()),
        "expires_at_ms": props.get("expires_at_ms"),
        **circumstances(lease),
    }


def _decides(item: Mapping[str, Any], caller: Any) -> bool:
    """Whether the caller holds a role that decides about ``item``.

    Without sign-in the local person on arbora's own page decides about every item.
    """
    holds_a_role = _caller_roles(caller) & set(item["approver_roles"])
    return any((caller.local_way == LOCAL_PAGE, holds_a_role))


def _in_person(caller: Any) -> bool:
    """A person who acts themselves; an agent run works in the session of who started it."""
    undelegated = acts_as_person(caller) and not caller.delegated
    return undelegated and not acts_in_run(caller.session)


def _reads_content(item: Mapping[str, Any], caller: Any) -> bool:
    """A person who decides about ``item`` themselves; no agent that acts for them."""
    return _in_person(caller) and _decides(item, caller)


def _visible(item: Mapping[str, Any], caller: Any) -> bool:
    """An approver sees its items; a proposer sees the state of its own proposals."""
    return item["proposer"] == caller.principal or _decides(item, caller)


async def _read(context: Any, approval_id: str) -> Mapping[str, Any]:
    if not approval_id.startswith(APPROVAL_ID_PREFIX):
        raise OperationRefused("INVALID_ARGUMENT", {"field": "approval_id"})
    lease = await _leases(context).get(
        tenant=context.caller.tenant, lease_id=approval_id
    )
    if not isinstance(lease, Mapping) or lease.get("kind") != ACTION_APPROVAL_KIND:
        raise OperationRefused("NOT_FOUND", {"approval_id": approval_id})
    return lease


#: The operations that change an approval rule; the approver reads the old one beside it.
_RULE_CHANGES = frozenset({"approvals.rules.set", "approvals.rules.remove"})


async def _rule_beside(
    approvals: Approvals,
    tenant: str,
    item: Mapping[str, Any],
    request: Mapping[str, Any],
) -> dict[str, Any]:
    """For an open change of an approval rule: the rule that it replaces."""
    if item["op"] not in _RULE_CHANGES or item["state"] != "pending":
        return {}
    try:
        changed = json.loads(request["arguments"])["action_kind"]
        return {"rule_now": await approvals.rule_now(str(changed), tenant)}
    except ApprovalRefusal as refusal:
        return {"rule_now": refusal.details()}


_DECIDED = ("ALREADY_DECIDED", "already_decided")
_CLOSED: Mapping[str, tuple[str, str]] = MappingProxyType(
    {"expired": ("PLAN_EXPIRED", "approval_expired")}
)


async def _checked(
    approvals: Approvals, caller: Any, lease: Mapping[str, Any], item: dict[str, Any]
) -> dict[str, Any]:
    """``item`` with a state that says what the approval check says (R918.15).

    An open item is ``pending`` only while it holds the request it stands for, and a closed
    one is ``approved`` only while the approval counts. Any other is ``not_verifiable``
    and says how to go on. Nobody can approve it; an approver may still deny it.
    """
    tenant = str(caller.tenant)
    if item["state"] == "pending" and await _ran(approvals, tenant, lease):
        # No person decided this item, and nobody has to any more.
        return {**item, "state": AUTO_APPROVED}
    return await _judged(approvals, caller, lease, item)


async def _ran(approvals: Approvals, tenant: str, lease: Mapping[str, Any]) -> bool:
    """Whether arbora approved this by itself; an unreadable answer leaves it to the check."""
    try:
        return await approvals.ran_by_itself(tenant, lease)
    except Exception:
        logger.warning("the record of a bypass can not be read", exc_info=True)
        return False


async def _judged(
    approvals: Approvals, caller: Any, lease: Mapping[str, Any], item: dict[str, Any]
) -> dict[str, Any]:
    tenant = str(caller.tenant)
    try:
        if item["state"] == "approved":
            done, _ = await approvals.approved(tenant, str(lease["lease_id"]))
            item = {
                **item,
                "decided_by": done.person,
                "decided_at_ms": done.decided_at_ms,
            }
        elif item["state"] == "pending":
            await approvals.check_open(tenant, lease)
    except ApprovalRefusal as refusal:
        return {**item, "state": "not_verifiable", **refusal.details()}
    if item["state"] in {"approved", "pending"}:
        return await _with_content(approvals, caller, lease, item)
    return item


async def _with_content(
    approvals: Approvals, caller: Any, lease: Mapping[str, Any], item: dict[str, Any]
) -> dict[str, Any]:
    """``item`` with what it asks for, for who decides about it and for nobody else."""
    if not _reads_content(item, caller):
        return item
    request = dict(lease["grant"])
    beside = await _rule_beside(approvals, str(caller.tenant), item, request)
    call = call_of(request).model_dump()
    return {**item, "call": call, "request": request, **beside}


def _answer(refusal: ApprovalRefusal | None) -> dict[str, Any]:
    if refusal is None:
        return {"allowed": True}
    return {"allowed": False, "code": refusal.code, **refusal.details()}


async def _answers(
    context: Any, lease: Mapping[str, Any], item: Mapping[str, Any]
) -> dict[str, Any]:
    """Whether the caller could approve and could deny ``item`` now."""
    caller, state = context.caller, _state(lease, _now_ms(context))
    closed: ApprovalRefusal | None = None
    if not _decides(item, caller):
        closed = ApprovalRefusal("APPROVAL_REQUIRED", "decider_not_approver")
    elif not _in_person(caller):
        closed = ApprovalRefusal("APPROVAL_REQUIRED", "decider_not_a_person")
    elif state != "pending":
        closed = ApprovalRefusal(*_CLOSED.get(state, _DECIDED))
    refusal = closed or await approvals_of(context).refusal_for(lease, caller)
    return {"approve": _answer(refusal), "deny": _answer(closed)}


def caller_roles(caller: Any) -> frozenset[str]:
    """The roles a verified caller holds, from its roles and engine claims."""
    return _caller_roles(caller)


async def _all_checked(
    context: Any, found: list[tuple[Mapping[str, Any], dict[str, Any]]]
) -> list[dict[str, Any]]:
    """Every found item with the answer of the approval check, a few at a time."""
    approvals = approvals_of(context).for_one_list()
    slots = asyncio.Semaphore(_CHECKS)

    async def check(lease: Mapping[str, Any], item: dict[str, Any]) -> dict[str, Any]:
        async with slots:
            return await _checked(approvals, context.caller, lease, item)

    return list(await asyncio.gather(*(check(*row) for row in found)))


def _is_asked_for(item: Mapping[str, Any], params: Mapping[str, Any]) -> bool:
    """Whether ``item`` passes the filters of the request."""
    role = params.get("approver_role")
    return all(
        (
            params.get("state") in (None, item["state"]),
            params.get("gate_class") in (None, item["gate_class"]),
            not role or role in item["approver_roles"],
        )
    )


def _pages(context: Any, params: Mapping[str, Any]) -> ApprovalPages:
    """The items that the request asks for, of those that the caller may see."""
    now_ms = _now_ms(context)

    def shown(lease: Mapping[str, Any]) -> dict[str, Any] | None:
        item = _item(lease, now_ms)
        wanted = _is_asked_for(item, params) and _visible(item, context.caller)
        return item if wanted else None

    return ApprovalPages(_leases(context), context.caller.tenant, shown)


async def _found(
    context: Any, params: Mapping[str, Any]
) -> tuple[list[tuple[Mapping[str, Any], dict[str, Any]]], str | None]:
    """The items of the request, and where the next ones begin; ``None`` at the end."""
    pages, cursor, limit = (
        _pages(context, params),
        params.get("cursor"),
        params["limit"],
    )
    if params.get("state"):
        return await pages.of_status(_STATUS_OF[params["state"]], cursor, limit)
    try:
        return await pages.of_all(cursor, limit)
    except ValueError:
        raise OperationRefused("INVALID_ARGUMENT", {"field": "cursor"}) from None


async def handle_approvals_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Pending, decided and expired items the caller may see, filtered."""
    found, cursor = await _found(context, params)
    items = await _all_checked(context, found)
    own = await _ran_for(context, params["limit"])
    return {"items": items, "next_cursor": cursor, **own}


_NOT_READABLE = "What arbora approved in your place can not be read now."


async def _ran_for(context: Any, limit: int) -> dict[str, Any]:
    """What arbora approved in the caller's place; empty without any."""
    check = _bypass_of(context)
    if check is None:
        return {}
    try:
        done = await check.executions_of(context.caller.session, limit)
    except Exception:  # the list of what waits is served without this part
        logger.warning("the records of the bypass can not be read", exc_info=True)
        return {"auto_approved_note": _NOT_READABLE}
    return {"auto_approved": done} if done else {}


def _bypass_of(context: Any) -> Any:
    bound = getattr(context.operation_services, "approvals", None)
    return getattr(bound, "bypass", None)


async def handle_approvals_bypass_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Whether arbora approves in a person's place now; the switch is on the host."""
    check = _bypass_of(context)
    switch = check.now() if check else None
    if switch is None or switch.tenant != str(context.caller.tenant):
        return {"on": False}
    state = {"on": True, "since_ms": switch.since_ms, "until_ms": switch.until_ms}
    # Whose mode it is only this person learns.
    own = await check.of(context.caller.session)
    return {**state, "person": switch.person} if own else state


async def handle_approvals_get(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """One item; an item the caller may not see answers as an absent one."""
    lease = await _read(context, params["approval_id"])
    item = _item(lease, _now_ms(context))
    if not _visible(item, context.caller):
        raise OperationRefused("NOT_FOUND", {"approval_id": params["approval_id"]})
    shown = await _checked(approvals_of(context), context.caller, lease, item)
    return {"item": {**shown, "decide": await _answers(context, lease, item)}}


async def _open_items(context: Any, now_ms: int) -> list[tuple[dict[str, Any], int]]:
    """Every item that waits, with the time it was asked; the list is read to its end."""

    def read(cursor: Any) -> Any:
        return _leases(context).list(
            tenant=context.caller.tenant,
            kind=ACTION_APPROVAL_KIND,
            status="active",
            cursor=cursor,
            limit=100,
        )

    leases = [
        lease async for page in all_pages(read) for lease in page.get("leases") or ()
    ]
    rows = [(_item(one, now_ms), int(one.get("issued_at_ms") or 0)) for one in leases]
    return [(item, issued) for item, issued in rows if item["state"] == "pending"]


async def _digest_counts(
    context: Any, params: Mapping[str, Any]
) -> tuple[list[dict[str, Any]], int]:
    now_ms = _now_ms(context)
    counts: dict[str, dict[str, Any]] = {}
    for item, issued in await _open_items(context, now_ms):
        if issued < params["since_ms"]:
            continue
        row = counts.setdefault(
            str(item["gate_class"]),
            {"gate_class": item["gate_class"], "pending": 0, "oldest_age_ms": 0},
        )
        row["pending"] += 1
        row["oldest_age_ms"] = max(row["oldest_age_ms"], now_ms - issued)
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


def _reauthenticated(done: Any, caller: Any) -> bool:
    """Whether an own request was approved with a fresh second factor."""
    return done.sole_approver and own_factor(caller) is not None


async def _recorded_own(context: Any, lease: Mapping[str, Any]) -> bool:
    """Record the caller's approval before the engine takes it; whether it is a reauthenticated own."""
    try:
        done = await approvals_of(context).record(lease, context.caller)
    except ApprovalRefusal as refusal:
        raise refused(refusal, approval_id=lease.get("lease_id")) from refusal
    return _reauthenticated(done, context.caller)


async def handle_approvals_decide(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Approve or deny one pending item, bound to the reviewed plan digest."""
    now_ms = _now_ms(context)
    lease = await _read(context, params["approval_id"])
    item = _item(lease, now_ms)
    caller = context.caller
    if not _decides(item, caller):
        # A foreign or unauthorised item answers exactly like an absent one.
        raise OperationRefused("NOT_FOUND", {"approval_id": params["approval_id"]})
    if item["plan_digest"] != params["plan_digest"]:
        raise OperationRefused("PLAN_MISMATCH", {"approval_id": params["approval_id"]})
    target = _DECISION_STATUS[params["decision"]]
    if lease.get("status") == target:
        return {"item": item, "changed": False}
    if item["state"] == "expired":
        raise OperationRefused("PLAN_EXPIRED", {"approval_id": params["approval_id"]})
    if item["state"] != "pending":
        raise OperationRefused("ALREADY_DECIDED", {"state": item["state"]})
    own = params["decision"] == "approved" and await _recorded_own(context, lease)
    answer = await _leases(context).transition(
        tenant=caller.tenant,
        lease_id=params["approval_id"],
        expected_revision=int(lease["revision"]),
        to=target,
        # Of two people who decide at once, the engine takes one.
        idempotency_key=key_of_attempt("decide", params["approval_id"]),
    )
    if answer.get("outcome") != "applied":
        raise OperationRefused(
            "REVISION_CONFLICT", {"approval_id": params["approval_id"]}
        )
    return {
        "item": {**item, "state": _STATE_OF_STATUS[target]},
        "changed": True,
        "single_operator_reauth": own,
    }


#: Writes whose repeat finds the state in the engine that the first one left there.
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
            op_id="approvals.bypass.get",
            summary="Show whether arbora approves in a person's place",
            examples=("is the approval bypass on",),
            params=Params,
            result=ApprovalsBypassResult,
            handler="arbora.api.ops.approvals.handle_approvals_bypass_get",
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
    "handle_approvals_bypass_get",
    "handle_approvals_decide",
    "handle_approvals_digest",
    "handle_approvals_digest_send",
    "handle_approvals_get",
    "handle_approvals_list",
    "caller_roles",
    "operations",
    "specs",
]
