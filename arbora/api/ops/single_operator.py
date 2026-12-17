"""A sole human operator approving their own proposal (ARBORA-OPS-R918.9).

A proposer never approves its own item, with one exception for a deployment with one
person. The tenant's own identity directory, never a claim of the caller, must list
exactly one active human, that human must be the caller, and the caller must be an
undelegated human on a session whose second factor is fresh. The approval is then
recorded as a re-authenticated single-operator decision. In any other case the attempt
refuses ``SELF_APPROVAL``.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

import msgpack

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.engine_calls import engine_send_as_process
from arbora.identity.engine_admin import IdentityRefused

#: How recent the caller's second factor must be, in seconds.
FRESH_SECONDS = 300
_PAGE = 100
_MAX_PAGES = 20
_INACTIVE = frozenset({"disabled", "deprovisioned"})


async def _human_principals(context: Any) -> frozenset[str] | None:
    """The active human principals of the tenant, or ``None`` when it cannot be read."""
    port = context.services.get("identity_admin")
    if port is None:
        return None
    found: set[str] = set()
    after = None
    for _ in range(_MAX_PAGES):
        try:
            rows = await port.identity(
                context.client,
                context.caller.engine_claims,
                "user",
                "list",
                {"after": after, "limit": _PAGE},
                expect="users",
            )
        except (IdentityRefused, OSError, RuntimeError, ValueError):
            return None
        for row in rows or ():
            if row.get("kind") != "service" and row.get("status") not in _INACTIVE:
                found.add(str(row.get("principal_id")))
        if len(rows or ()) < _PAGE:
            return frozenset(found)
        after = rows[-1].get("principal_id")
    return None


def _fresh(caller: Any, now_ms: int) -> bool:
    mfa = getattr(caller, "mfa_at_ms", None)
    return (
        not getattr(caller, "delegated", True)
        and getattr(caller, "principal_kind", "") == "human"
        and getattr(caller, "credential_kind", "") == "session"
        and isinstance(mfa, int)
        and 0 <= now_ms - mfa <= FRESH_SECONDS * 1000
    )


def _refuse(item: Mapping[str, Any]) -> OperationRefused:
    return OperationRefused(
        "SELF_APPROVAL",
        {
            "approval_id": item.get("approval_id"),
            "approver_roles": list(item.get("approver_roles") or ()),
            "where": "a second human operator decides it with approvals.decide",
        },
    )


async def single_operator_reauth(context: Any, item: Mapping[str, Any]) -> None:
    """Allow the proposer to approve only as the tenant's one human, freshly signed in."""
    caller = context.caller
    clock = context.services.get("now_ms")
    now_ms = int(clock()) if callable(clock) else int(time.time() * 1000)
    if not _fresh(caller, now_ms):
        raise _refuse(item)
    humans = await _human_principals(context)
    if humans != frozenset({str(caller.principal)}):
        raise _refuse(item)
    await engine_send_as_process(
        context,
        "CreateNodeIfAbsent",
        {
            "node_id": f"approval-reauth:{caller.tenant}:{item.get('approval_id')}",
            "properties_msgpack": msgpack.packb(
                {
                    "type": "ApprovalReauth",
                    "node_type": "ApprovalReauth",
                    "tenant": str(caller.tenant),
                    "approval_id": item.get("approval_id"),
                    "approver": str(caller.principal),
                    "mfa_at_ms": int(caller.mfa_at_ms),
                    "reason": "single_operator_reauthentication",
                },
                use_bin_type=True,
            ),
        },
    )
