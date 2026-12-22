"""The authority of one invoke: the policy decision, the effect plan and the fleet-call checks (ARBORA-HOST-R038.11)."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import replace
from typing import Any

from arbora.api.invoke.action_class import action_class, shown_class
from arbora.api.invoke.executor import (
    prepare_executor,
)
from arbora.api.invoke.gate_class import (
    GateResolution,
    GateUnreadable,
    NoCommonRole,
    current_gate,
    resolve_gate,
)
from arbora.api.invoke.inner_calls import InnerPlan, gate_key
from arbora.api.invoke.pipeline_services import (
    _PLAN_GATED_CONFIRMS,
    FleetCallDecision,
    InvokeServices,
)
from arbora.api.invoke.plan import ConfirmingPerson, PlanBinding, bind_plan
from arbora.api.invoke.steps import (
    AnonymousCaller,
    RequestCaller,
    authenticate,
    principal_rule,
    require_scopes,
    require_tool_allowed,
)
from arbora.api.registry import (
    AuditClass,
    Confirm,
    Effect,
    Executor,
    PrincipalRule,
    Surface,
)
from arbora.core.claims import params_digest
from arbora.security.operation_result import OpError, OpResult
from arbora.security.run_tool_subset import run_tool_subset

_logger = logging.getLogger(__name__)


MFA_FRESH_SECONDS = 900


async def _policy(
    op: Any, caller: RequestCaller, services: InvokeServices
) -> OpError | None:
    try:
        allowed = await services.policy_gate.check_op(op, caller)
    except Exception:
        logging.getLogger(__name__).warning("authority call failed", exc_info=True)
        return OpError("POLICY_UNAVAILABLE")
    return None if allowed is True else OpError("POLICY_DENIED")


async def _base_authority(
    op: Any, caller: RequestCaller, services: InvokeServices
) -> OpError | None:
    for check in (principal_rule, require_scopes):
        refused = check(op, caller)
        if refused is not None:
            return refused
    return await _policy(op, caller, services)


def _anonymous_effect(
    op: Any, params: Mapping[str, Any], caller: RequestCaller
) -> OpError | None:
    """An anonymous effect runs only under an operator policy entry (R004.6)."""
    if not isinstance(caller, AnonymousCaller) or op.effect == Effect.READ:
        return None
    from arbora.security.anonymous import admit_effect

    target = str(params.get("target") or params.get("node_id") or "")
    code = admit_effect(op.id, target, params_digest(params))
    return None if code is None else OpError(code)


def split_envelope(
    op: Any, params: Mapping[str, Any]
) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    """The params without the op's envelope fields, and those fields (ARBORA-DATA-MARKET-R007.2).

    This is the one place the extension is separated, for every surface: the remainder is
    what validation, the plan digest, audit and reservation see.
    """
    fields = getattr(op, "envelope", ())
    if not fields:
        return params, {}
    kept = {k: v for k, v in params.items() if k not in fields}
    return kept, {k: params[k] for k in fields if params.get(k) is not None}


async def _effect(
    op: Any,
    params: Mapping[str, Any],
    caller: RequestCaller,
    surface: Surface,
    services: InvokeServices,
    *,
    plan_ref: str | None,
    gated: bool,
    inner: InnerPlan | None = None,
) -> OpError | OpResult | None:
    refused = _anonymous_effect(op, params, caller)
    if refused is not None:
        return refused
    return await _effect_plan(
        op,
        params,
        caller,
        surface,
        services,
        plan_ref=plan_ref,
        gated=gated,
        inner=inner,
    )


async def _effect_plan(
    op: Any,
    params: Mapping[str, Any],
    caller: RequestCaller,
    surface: Surface,
    services: InvokeServices,
    *,
    plan_ref: str | None,
    gated: bool,
    inner: InnerPlan | None = None,
) -> OpError | OpResult | None:
    if not gated:
        return OpError("PLAN_MISMATCH") if plan_ref is not None else None
    binding = bind_plan(op, params, caller, services.registry.digest, inner)
    if plan_ref is None:
        return await _issue_plan(op, binding, params, services)
    if op.confirm == Confirm.CONSOLE and not _console_ready(caller, surface):
        return OpError("PRINCIPAL_NOT_ALLOWED")
    return await _consume_plan(
        op, binding, params, plan_ref, (caller, surface), services
    )


async def _gate_now(
    op: Any, params: Mapping[str, Any], services: InvokeServices, binding: PlanBinding
) -> GateResolution:
    """The gate the engine answers now, with the operation whose rule it is."""
    subject = await _gate_subject(op, params, services, binding)
    gate = await current_gate(services.gate_reader, subject, binding.tenant)
    return gate if subject == op.id else replace(gate, subject=subject)


async def _gate_or_unreadable(
    op: Any, params: Mapping[str, Any], services: InvokeServices, binding: PlanBinding
) -> GateResolution | None:
    """The gate of now; ``None`` when no rule could be read, which approves nothing."""
    try:
        return await _gate_now(op, params, services, binding)
    except GateUnreadable:
        _logger.warning("the approval rule of %s is unreadable", op.id, exc_info=True)
        return None


async def _consume_plan(
    op: Any,
    binding: PlanBinding,
    params: Mapping[str, Any],
    plan_ref: str,
    who: tuple[RequestCaller, Surface],
    services: InvokeServices,
) -> OpError | None:
    """Consume a confirmed plan, unless its gate subject moved since it was issued."""
    caller, surface = who
    stale = await _subject_changed(op, binding, params, plan_ref, services)
    if stale is not None:
        return stale
    try:
        gate = await _gate_or_unreadable(op, params, services, binding)
        return await services.plans.consume(
            plan_ref,
            binding,
            gate=gate,
            person=_confirming_person(caller, surface, services),
            session=caller.session,
            gate_unreadable=gate is None,
        )
    except Exception:
        logging.getLogger(__name__).warning("authority call failed", exc_info=True)
        return OpError("UNAVAILABLE", {"reason": "plan lease unavailable"})


def _expiry(services: InvokeServices, gate: Any) -> dict[str, int]:
    """``expires_at_ms`` of the plan just issued, when the store can state it."""
    expiry = getattr(services.plans, "expiry_ms", None)
    return {"expires_at_ms": expiry(gate)} if callable(expiry) else {}


def _judged_class(gate: Any) -> dict[str, str]:
    """``action_class`` when another class than the plan's operation is gated."""
    return {"action_class": shown_class(gate.subject)} if gate.subject else {}


async def _gate_subject(
    op: Any, params: Mapping[str, Any], services: InvokeServices, binding: PlanBinding
) -> str:
    """The action class whose approval rule gates this plan.

    It is the plan's own operation, but for a rule change and for a connector call, which
    is gated as the tool it calls (ARBORA-OPS-R867.4). A plan that covers an inner call is
    gated by the rules of both (ARBORA-OPS-R918.20).
    """
    from arbora.api.ops.approval_rule_admin import RULE_OPERATIONS, gate_subject

    if op.id not in RULE_OPERATIONS:
        own = action_class(str(op.id), params)
        return gate_key(op, own, binding.inner)
    return await gate_subject(op.id, params, services.gate_reader, binding.tenant)


async def _plan_gate(
    op: Any, params: Mapping[str, Any], services: InvokeServices, binding: PlanBinding
) -> Any:
    """The gate a plan is issued under, recording the rule it was resolved from."""
    subject = await _gate_subject(op, params, services, binding)
    gate = await resolve_gate(services.gate_reader, subject, binding.tenant)
    return gate if subject == op.id else replace(gate, subject=subject)


async def _subject_changed(
    op: Any,
    binding: PlanBinding,
    params: Mapping[str, Any],
    plan_ref: str,
    services: InvokeServices,
) -> OpError | None:
    """A rule change whose gate subject moved since its plan was issued is stale.

    The rule a change replaces can itself change between the plan and the confirmation;
    a plan issued as an ungated edit must not run as a weakening of the new rule.
    """
    from arbora.api.ops.approval_rule_admin import RULE_OPERATIONS

    if op.id not in RULE_OPERATIONS:
        return None
    try:
        now = await _gate_subject(op, params, services, binding)
        lease, refusal = await services.plans.validate(plan_ref, binding)
    except Exception:
        logging.getLogger(__name__).warning("authority call failed", exc_info=True)
        return OpError("UNAVAILABLE", {"reason": "plan lease unavailable"})
    if refusal is not None or lease is None:
        return None
    issued = (lease.get("grant") or {}).get("gate_subject", "")
    return None if issued == (now if now != op.id else "") else OpError("PLAN_STALE")


async def _issued(
    op: Any,
    binding: PlanBinding,
    params: Mapping[str, Any],
    services: InvokeServices,
) -> tuple[Any, str] | OpError:
    """The gate and the reference of a new plan, or why there is none."""
    try:
        gate = await _plan_gate(op, params, services, binding)
        reference = await services.plans.issue(binding, params, gate)
    except NoCommonRole as nobody:
        return OpError("POLICY_DENIED", {"reason": str(nobody)})
    except Exception:
        logging.getLogger(__name__).warning("authority call failed", exc_info=True)
        reference = ""
    if not isinstance(reference, str) or not reference:
        return OpError("UNAVAILABLE", {"reason": "plan lease unavailable"})
    return gate, reference


async def _issue_plan(
    op: Any,
    binding: PlanBinding,
    params: Mapping[str, Any],
    services: InvokeServices,
) -> OpResult | OpError:
    issued = await _issued(op, binding, params, services)
    if isinstance(issued, OpError):
        return issued
    gate, reference = issued
    details: dict[str, Any] = {
        "plan_ref": reference,
        "op": op.id,
        "effect": op.effect.value,
    }
    details.update(_judged_class(gate))
    details.update(_expiry(services, gate))
    if op.confirm == Confirm.CONSOLE:
        details["console_url"] = f"/console/confirm/{reference}"
        return OpResult(code="STEP_UP_REQUIRED", details=details)
    return OpResult(code="CONFIRMATION_REQUIRED", details=details)


async def issue_bound_plan(
    op: Any, params: Mapping[str, Any], caller: Any, services: InvokeServices
) -> OpResult | OpError:
    """Issue a plan for ``op`` over ``params``, bound exactly as the pipeline binds it.

    A handler that discovers what needs confirming only by running (the
    composed-execution write preview, ARBORA-PTE-R005) issues its plan here, so
    the confirming call consumes it through the ordinary plan path.
    """
    binding = bind_plan(op, params, caller, services.registry.digest)
    return await _issue_plan(op, binding, params, services)


def _requires_plan(op: Any, resolved_from_intent: bool) -> bool:
    return op.confirm in _PLAN_GATED_CONFIRMS or (
        op.effect == Effect.WRITE and resolved_from_intent
    )


def _plan_gated(op: Any, resolved_from_intent: bool, require_plan: bool) -> bool:
    """A plan gates the call by the op's own rule, or because the caller asked.

    The caller's control only adds a gate on a non-read effect; it never
    lowers the gate an operation already carries (ARBORA-OPS-R007.3).
    """
    return _requires_plan(op, resolved_from_intent) or (
        require_plan and op.effect != Effect.READ
    )


def _roles_of(caller: RequestCaller) -> frozenset[str]:
    """The roles a verified caller holds, from its roles and its engine claims."""
    roles = set(getattr(caller, "roles", None) or ())
    roles.update(caller.engine_claims.get("roles") or ())
    return frozenset(str(role) for role in roles)


def _confirming_person(
    caller: RequestCaller, surface: Surface, services: InvokeServices
) -> ConfirmingPerson | None:
    """The caller as the person confirming on the console, or ``None``."""
    if not _console_ready(caller, surface):
        return None

    async def transition(**request: Any) -> Any:
        async with services.runtime.as_caller(caller) as client:
            return await client.control_leases.transition(**request)

    assert caller.mfa_at_ms is not None
    return ConfirmingPerson(_roles_of(caller), caller.mfa_at_ms, transition)


def _console_ready(caller: RequestCaller, surface: Surface) -> bool:
    if (
        surface != Surface.CONSOLE
        or caller.delegated
        or caller.mfa_at_ms is None
        or caller.principal_kind != "human"
        or caller.credential_kind != "session"
    ):
        return False
    import time

    age_ms = int(time.time() * 1000) - caller.mfa_at_ms
    return 0 <= age_ms <= MFA_FRESH_SECONDS * 1000


def _effect_authority_valid(
    effect: Effect, confirm: Confirm, principals: PrincipalRule
) -> bool:
    """Destructive effects need a plan; admin effects need an undelegated human."""
    if effect == Effect.DESTRUCTIVE:
        return confirm == Confirm.PLAN
    if effect == Effect.ADMIN:
        return (
            confirm == Confirm.CONSOLE and principals == PrincipalRule.HUMAN_UNDELEGATED
        )
    return True


def _fleet_types_valid(decision: FleetCallDecision) -> bool:
    if not isinstance(decision.required_scopes, frozenset) or not isinstance(
        decision.executor_scopes, frozenset
    ):
        return False
    typed = all(
        isinstance(value, expected)
        for value, expected in (
            (decision.effect, Effect),
            (decision.confirm, Confirm),
            (decision.principals, PrincipalRule),
            (decision.executor, Executor),
        )
    )
    return typed and all(
        isinstance(scope, str) and bool(scope) and "*" not in scope
        for scope in decision.required_scopes | decision.executor_scopes
    )


def _fleet_executor_valid(op: Any, decision: FleetCallDecision) -> bool:
    if decision.executor == Executor.CALLER:
        return (
            decision.credential_mode == "delegated"
            and not decision.executor_scopes
            and decision.subject_id is None
        )
    return (
        decision.credential_mode == "service"
        and bool(decision.required_scopes)
        and bool(decision.executor_scopes)
        and isinstance(decision.subject_id, str)
        and 1 <= len(decision.subject_id) <= 256
        and op.audit != AuditClass.NONE
    )


def _valid_fleet_decision(op: Any, decision: FleetCallDecision) -> bool:
    return (
        _fleet_types_valid(decision)
        and _effect_authority_valid(
            decision.effect, decision.confirm, decision.principals
        )
        and _fleet_executor_valid(op, decision)
    )


async def _refresh(
    caller: RequestCaller | None, services: InvokeServices
) -> RequestCaller | OpError:
    refused = authenticate(caller)
    if refused is not None:
        return refused
    assert caller is not None
    try:
        current = await services.runtime.verify_current(caller)
    except Exception:
        logging.getLogger(__name__).warning("authority call failed", exc_info=True)
        return OpError("UNAUTHENTICATED")
    refused = authenticate(current)
    if refused is not None:
        return refused
    if (current.principal, current.tenant, current.principal_kind) != (
        caller.principal,
        caller.tenant,
        caller.principal_kind,
    ):
        return OpError("UNAUTHENTICATED")
    current = replace(current, request_id=caller.request_id)
    if current != caller:
        return OpError("UNAUTHENTICATED")
    return current


async def authorize(
    op: Any,
    params: Mapping[str, Any],
    caller: RequestCaller,
    services: InvokeServices,
    decision: FleetCallDecision | None,
) -> OpError | None:
    refreshed = await _refresh(caller, services)
    if isinstance(refreshed, OpError):
        return refreshed
    refused = await _base_authority(op, caller, services)
    if refused is not None:
        return refused
    refused = require_tool_allowed(
        op, params, run_tool_subset(), fleet_call=decision is not None
    )
    if refused is not None:
        return refused
    if services.resource_gate is not None and decision is not None:
        refused = await services.resource_gate(op, params, caller, decision)
        if refused is not None:
            return refused
    return await prepare_executor(
        op,
        params,
        caller,
        services.runtime,
        verified_subject=decision.subject_id if decision else None,
    )


def identity_gate(
    op: Any, caller: RequestCaller, surface: Surface, config: Any
) -> OpError | None:
    """Admin identity operations need the console and a fresh second factor.

    ARBORA-IDENTITY-R018.6. The exact scope is checked with every other scope
    before this runs. The age bound is ``identity.admin.mfa_max_age_seconds``.
    """
    if not (op.id.startswith("identity.") and "identity:admin" in op.scopes):
        return None
    if surface != Surface.CONSOLE:
        return OpError("CONSOLE_ORIGIN_REQUIRED")
    if op.effect == Effect.READ:
        return None
    import time

    limit = getattr(config, "identity_admin_mfa_max_age_seconds", 300)
    limit = min(900, max(60, int(limit))) if isinstance(limit, int) else 300
    if caller.mfa_at_ms is None:
        return OpError("MFA_STALE")
    age_ms = int(time.time() * 1000) - caller.mfa_at_ms
    return None if 0 <= age_ms <= limit * 1000 else OpError("MFA_STALE")
