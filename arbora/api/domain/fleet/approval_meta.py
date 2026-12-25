"""The approval reference a connector call carries (ARBORA-OPS-R009.5).

One helper at the one chokepoint: every child call path (the dedicated
service-credential session, the OAuth-gated session, and the fleet gateway's
delegated and service calls) builds its ``tools/call`` ``_meta`` here, so the
key and its shape exist once.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.access.approval_decision import ApprovalRefusal
from arbora.access.approval_leases import APPROVAL_ID_PREFIX

__all__ = [
    "APPROVAL_META_KEY",
    "approval_call_kwargs",
    "approval_kwargs",
    "checked_approval_ref",
]

#: The ``_meta`` key a connector reads the approval reference from.
APPROVAL_META_KEY = "arbora/approval_ref"


def _carried(approval_ref: str, voucher: str) -> dict[str, str]:
    from scion_sdk.mcp.approval_voucher import VOUCHER_META_KEY

    fields = {APPROVAL_META_KEY: approval_ref, VOUCHER_META_KEY: voucher}
    return {key: value for key, value in fields.items() if value}


def approval_call_kwargs(
    approval_ref: str, voucher: str = ""
) -> dict[str, dict[str, str]]:
    """The ``meta`` keyword of one connector ``tools/call``; empty without approval.

    ``voucher`` opens this one call, so it is built in here and goes nowhere else.
    """
    meta = _carried(approval_ref, voucher)
    return {"meta": meta} if meta else {}


def approval_kwargs(approval_ref: str) -> dict[str, str]:
    """Keyword arguments a transport receives; empty when no approval exists."""
    return {"approval_ref": approval_ref} if approval_ref else {}


async def _plan_needs_approval(leases: Any, tenant: str, plan_ref: str) -> bool:
    """Whether the plan was gated by the engine, so its approval must exist."""
    plan = await leases.get(tenant=tenant, lease_id=plan_ref)
    grant = plan.get("grant") if isinstance(plan, Mapping) else None
    return not isinstance(grant, Mapping) or grant.get("gate_source") != "default"


async def checked_approval_ref(
    leases: Any,
    approvals: Any,
    *,
    tenant: str,
    idempotency_key: str | None,
    op_id: str,
) -> str:
    """The approval reference of a plan-confirmed call, when a person's approval counts.

    A call that carries no ``plan:<ref>`` key has no approval and returns ``""``.

    Raises:
        ApprovalRefusal: the approval does not count or is for another operation.
    """
    key = idempotency_key or ""
    if not key.startswith("plan:"):
        return ""
    plan_ref = key[len("plan:") :]
    approval_id = APPROVAL_ID_PREFIX + plan_ref.removeprefix("arbora_plan:")
    lease = await leases.get(tenant=tenant, lease_id=approval_id)
    if lease is None and not await _plan_needs_approval(leases, tenant, plan_ref):
        return ""
    _done, request = await approvals().approved(tenant, approval_id)
    if request.grant.get("op_id") != op_id:
        raise ApprovalRefusal("PLAN_MISMATCH", "approval_content_changed")
    return approval_id
