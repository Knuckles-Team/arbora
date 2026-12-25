"""The approval that one connector call carries: a proof, or the bare reference.

A connector with an identity of its own gets a proof that it redeems (ARBORA-FLEET-R103).
Any other connector that shares a key with arbora gets a signed voucher, made when its
session is open (ARBORA-FLEET-R103.5). The rest get the reference of the approval that
arbora itself used up when it consumed the plan (ARBORA-OPS-R009.5).
"""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable, Mapping
from contextlib import AbstractAsyncContextManager
from typing import Any

from arbora.api.domain.fleet.approval_proof_models import ApprovedPlan
from arbora.api.invoke.action_class import action_class
from arbora.api.invoke.inner_calls import gate_key
from arbora.api.invoke.plan import bind_plan

__all__ = [
    "PROOFS_BINDING",
    "VOUCHERS_BINDING",
    "ApprovalScope",
    "approval_scope",
    "plain_scope",
]

#: The runtime binding that holds the host's ``ApprovalProofs``.
PROOFS_BINDING = "approval_proofs"
#: The runtime binding that holds the host's ``ApprovalVouchers``.
VOUCHERS_BINDING = "approval_vouchers"
_PLAN_KEY = "plan:"

ApprovalScope = Callable[[Mapping[str, Any]], AbstractAsyncContextManager[str]]


def plain_scope(approval_ref: str) -> ApprovalScope:
    """The scope of a call that carries ``approval_ref`` unchanged."""
    return lambda _arguments: contextlib.nullcontext(approval_ref)


def scope_or_plain(scope: ApprovalScope | None, approval_ref: str) -> ApprovalScope:
    """The given scope, or the plain one of a caller that names none."""
    return scope or plain_scope(approval_ref)


def _own_plan(context: Any, params: Mapping[str, Any], op: Any) -> tuple[Any, ...]:
    """The plan that this call itself was confirmed with."""
    binding = bind_plan(op, params, context.caller, context.registry_digest)
    # The class whose rule gated the plan, the built-in one included.
    judged = gate_key(op, action_class(op.id, params), binding.inner)
    return str(context.idempotency_key).removeprefix(_PLAN_KEY), binding, judged


def _approved_plan(
    context: Any, params: Mapping[str, Any], op: Any, approval_ref: str
) -> ApprovedPlan:
    """The plan of this call, or the outer plan that covers it (ARBORA-OPS-R918.20)."""
    covering = getattr(context, "covered_by", None)
    if covering is not None:
        named = (covering.plan_ref, covering.binding, covering.action_class)
    else:
        named = _own_plan(context, params, op)
    plan_ref, binding, judged = named
    return ApprovedPlan(
        plan_ref=plan_ref,
        approval_id=approval_ref,
        tenant=context.caller.tenant,
        caller=context.caller.principal,
        binding=binding,
        action_class=judged,
        by_local_person=_approved_here(context, covering),
        session=context.caller.session,
        left_to_arbora=_left_to_arbora(context, params, op),
    )


def _left_to_arbora(
    context: Any, params: Mapping[str, Any], op: Any
) -> Callable[[], Awaitable[bool]]:
    """Ask the gateway again what only a person may approve (ARBORA-OPS-R918.29)."""

    async def asked() -> bool:
        gateway = context.services["fleet_gateway"]
        now = await gateway.effect(op, params, context.caller)
        return now.only_a_person is False and now.definition == op.definition

    return asked


def _approved_here(context: Any, covering: Any) -> bool:
    """Whether the person at the machine confirmed the plan, without a sign-in.

    An inner call has no way of its own; the plan of the outer call covers it.
    """
    from arbora.security import anonymous

    inner = covering is not None and anonymous.enabled()
    return bool(context.caller.local_way) or inner


def _keeper(context: Any, connector: str) -> Any:
    """Who hands the approval to ``connector``: its own proofs go before a voucher."""
    bound = (context.services.get(name) for name in (PROOFS_BINDING, VOUCHERS_BINDING))
    tenant = context.caller.tenant
    return next((k for k in bound if k and k.covers(tenant, connector)), None)


def approval_scope(
    context: Any, params: Mapping[str, Any], op: Any, approval_ref: str
) -> ApprovalScope:
    """How the call of ``params`` presents its approval to the connector."""
    connector = str(params["server"])
    keeper = _keeper(context, connector) if approval_ref else None
    if keeper is None:
        return plain_scope(approval_ref)
    from arbora.api.invoke.plan_outcome import DISPATCH_TIMEOUT_SECONDS

    plan = _approved_plan(context, params, op, approval_ref)

    def opened(arguments: Mapping[str, Any]) -> AbstractAsyncContextManager[str]:
        return keeper.opened(
            plan,
            connector,
            str(params["tool"]),
            arguments,
            lifetime_s=DISPATCH_TIMEOUT_SECONDS,
        )

    return opened
