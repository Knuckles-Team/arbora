"""The approval that one connector call carries: a proof, or the bare reference.

A connector with an identity of its own gets a proof that it redeems (ARBORA-FLEET-R103).
Any other connector gets the reference of the approval that arbora itself used up when
it consumed the plan, before the call left arbora (ARBORA-OPS-R009.5).
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Mapping
from contextlib import AbstractAsyncContextManager
from typing import Any

from arbora.api.domain.fleet.approval_proof_models import ApprovedPlan
from arbora.api.invoke.action_class import action_class
from arbora.api.invoke.plan import bind_plan

__all__ = ["PROOFS_BINDING", "ApprovalScope", "approval_scope", "plain_scope"]

#: The runtime binding that holds the host's ``ApprovalProofs``.
PROOFS_BINDING = "approval_proofs"
_PLAN_KEY = "plan:"

ApprovalScope = Callable[[Mapping[str, Any]], AbstractAsyncContextManager[str]]


def plain_scope(approval_ref: str) -> ApprovalScope:
    """The scope of a call that carries ``approval_ref`` unchanged."""
    return lambda _arguments: contextlib.nullcontext(approval_ref)


def scope_or_plain(scope: ApprovalScope | None, approval_ref: str) -> ApprovalScope:
    """The given scope, or the plain one of a caller that names none."""
    return scope or plain_scope(approval_ref)


def approval_scope(
    context: Any, params: Mapping[str, Any], op: Any, approval_ref: str
) -> ApprovalScope:
    """How the call of ``params`` presents its approval to the connector."""
    proofs = context.services.get(PROOFS_BINDING)
    connector = str(params["server"])
    if not approval_ref or proofs is None:
        return plain_scope(approval_ref)
    if not proofs.covers(context.caller.tenant, connector):
        return plain_scope(approval_ref)
    from arbora.api.invoke.pipeline import DISPATCH_TIMEOUT_SECONDS

    plan = ApprovedPlan(
        plan_ref=str(context.idempotency_key).removeprefix(_PLAN_KEY),
        approval_id=approval_ref,
        tenant=context.caller.tenant,
        caller=context.caller.principal,
        binding=bind_plan(op, params, context.caller, context.registry_digest),
        action_class=action_class(op.id, params),
    )

    def opened(arguments: Mapping[str, Any]) -> AbstractAsyncContextManager[str]:
        return proofs.opened(
            plan,
            connector,
            str(params["tool"]),
            arguments,
            lifetime_s=DISPATCH_TIMEOUT_SECONDS,
        )

    return opened
