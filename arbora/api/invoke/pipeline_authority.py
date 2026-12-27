"""The authority of one invoke: the policy decision, the effect plan and the fleet-call checks (ARBORA-HOST-R038.11)."""

from __future__ import annotations

import logging
import time
from collections.abc import Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import Any, cast

from arbora.api.invoke.action_class import action_class, shown_class
from arbora.api.invoke.executor import (
    prepare_executor,
)
from arbora.api.invoke.gate_class import (
    GateResolution,
    GateUnreadable,
    NoPlan,
    current_gate,
    resolve_gate,
)
from arbora.api.invoke.hidden_removals import milder_way
from arbora.api.invoke.inner_calls import InnerPlan, gate_key
from arbora.api.invoke.pipeline_services import (
    _PLAN_GATED_CONFIRMS,
    FleetCallDecision,
    InvokeServices,
)
from arbora.api.invoke.plan import PlanBinding, bound_plan, gate_refusal
from arbora.api.invoke.plan_refusals import (
    EARLIER_CALL_RUNS,
    ConfirmingPerson,
    PersonStanding,
)
from arbora.api.invoke.rule_kinds import RULE_OPERATIONS
from arbora.api.invoke.run_requests import (
    answers_own_run,
    asking_a_person,
    waiting_words,
)
from arbora.api.invoke.steps import (
    LOCAL_PAGE,
    AnonymousCaller,
    RequestCaller,
    authenticate,
    principal_rule,
    refuse_host_read_in_run,
    require_scopes,
    require_tool_allowed,
    require_within_limits,
)
from arbora.api.registry import (
    AuditClass,
    Confirm,
    Effect,
    Executor,
    PrincipalRule,
    Surface,
)
from arbora.core.kept_text import said_before
from arbora.run_origin import in_agent_run
from arbora.security.operation_result import OpError, OpResult
from arbora.security.run_authority import RunCredentialLease
from arbora.security.run_limits import run_limits
from arbora.security.run_tool_subset import inside_agent_run, run_tool_subset

_logger = logging.getLogger(__name__)


MFA_FRESH_SECONDS = 900
_CLOCK_SKEW_MS = 5_000


async def _policy(
    op: Any, caller: RequestCaller, services: InvokeServices
) -> OpError | None:
    try:
        allowed = await services.policy_gate.check_op(op, caller)
    except Exception:
        logging.getLogger(__name__).warning("authority call failed", exc_info=True)
        return OpError("POLICY_UNAVAILABLE")
    if allowed is True:
        return None
    return OpError("POLICY_DENIED", {"reason": "not_allowed_by_policy"})


async def base_authority(
    op: Any, caller: RequestCaller, services: InvokeServices
) -> OpError | None:
    for check in (principal_rule, require_scopes):
        refused = check(op, caller)
        if refused is not None:
            return refused
    return await _policy(op, caller, services)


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
    binding = await bound_plan(op, params, caller, services.registry.digest, inner)
    if plan_ref is None:
        return await _issue_plan(op, binding, params, services, caller)
    if op.confirm == Confirm.CONSOLE and not _console_ready(caller, surface, plan_ref):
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


async def gate_of_plan(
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
        gate = await gate_of_plan(op, params, services, binding)
        return await services.plans.consume(
            plan_ref,
            binding,
            gate=gate,
            person=_confirming_person(caller, surface, services, plan_ref),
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
    from arbora.api.ops.approval_rule_admin import gate_subject

    if op.id not in RULE_OPERATIONS:
        own = action_class(str(op.id), params)
        return gate_key(op, own, binding.inner)
    return await gate_subject(
        op.id, params, services.gate_reader, binding.tenant, services.registry
    )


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


def _within_the_run(gate: Any, session: Any) -> Any:
    """``gate`` with no longer time than the run that asks may still work.

    Its call can not be sent after that, so a later yes would mean nothing
    (ARBORA-PTE-R005.1). The person sees this time as the end of the question.
    """
    lease = getattr(getattr(session, "actor", None), "credential_lease", None)
    if not isinstance(lease, RunCredentialLease):
        return gate
    left_ms = max(1, int((lease.run_deadline - time.time()) * 1000))
    return replace(gate, expires_in_ms=min(gate.expires_in_ms, left_ms))


async def _issued(
    op: Any,
    binding: PlanBinding,
    params: Mapping[str, Any],
    services: InvokeServices,
    caller: Any,
) -> tuple[Any, str] | OpError:
    """The gate and the reference of a new plan, or why there is none."""
    try:
        gate = await _plan_gate(op, params, services, binding)
        gate = _within_the_run(gate, caller.session)
        reference = await services.plans.issue(binding, params, gate)
    except NoPlan as why:
        return OpError("POLICY_DENIED", {"reason": str(why)})
    except Exception:
        logging.getLogger(__name__).warning("authority call failed", exc_info=True)
        reference = ""
    if not isinstance(reference, str) or not reference:
        return OpError("UNAVAILABLE", {"reason": "plan lease unavailable"})
    return gate, reference


async def _waits_for_somebody(
    gate: Any, reference: str, services: InvokeServices, caller: Any
) -> bool:
    """Whether a run has to wait with its new plan (ARBORA-OPS-R918.29).

    It does not while its person lets arbora approve: it sends the plan back at once, and
    arbora then judges and records the approval as for every other caller.
    """
    wait = getattr(services.plans, "approval_wait", None)
    if wait is None or not (gate.asks and in_agent_run()):
        return bool(gate.asks)
    who = caller.tenant, caller.principal, caller.session
    try:
        return await wait(reference, *who) is not None
    except Exception:
        _logger.warning("a new plan is taken to wait", exc_info=True)
        return True


async def _issue_plan(
    op: Any,
    binding: PlanBinding,
    params: Mapping[str, Any],
    services: InvokeServices,
    caller: Any,
) -> OpResult | OpError:
    issued = await _issued(op, binding, params, services, caller)
    if isinstance(issued, OpError):
        return issued
    gate, reference = issued
    details: dict[str, Any] = {
        "plan_ref": reference,
        "op": op.id,
        "effect": op.effect.value,
    }
    asks = await _waits_for_somebody(gate, reference, services, caller)
    details.update(_judged_class(gate) | waiting_words(asks, reference))
    details.update(_expiry(services, gate) | milder_way(op.id) | said_before(op.id))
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
    op = asking_a_person(op)
    binding = await bound_plan(op, params, caller, services.registry.digest)
    return await _issue_plan(op, binding, params, services, caller)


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


def shows_held_plan(op: Any, plan_ref: str | None) -> bool:
    """Whether the call only makes the plan that a person then confirms on the page."""
    return bool(op.confirm == Confirm.CONSOLE and plan_ref is None)


def _needs_no_factor(op: Any, caller: RequestCaller, plan_ref: str | None) -> bool:
    """A read, a held plan that is only shown now, or one the person just confirmed."""
    given = caller.confirmation
    confirmed = given is not None and given.plan_ref == plan_ref
    own = confirmed and op.confirm == Confirm.CONSOLE
    return op.effect == Effect.READ or shows_held_plan(op, plan_ref) or own


def console_gate(
    op: Any,
    caller: RequestCaller,
    surface: Surface,
    config: Any,
    plan_ref: str | None,
) -> OpError | None:
    """What a call needs that a person confirms on arbora's own page."""
    refused = identity_gate(op, caller, surface, config, plan_ref)
    if refused is not None or op.confirm != Confirm.CONSOLE:
        return refused
    if _console_ready(caller, surface, plan_ref):
        return None
    return OpError("PRINCIPAL_NOT_ALLOWED")


def _confirming_person(
    caller: RequestCaller, surface: Surface, services: InvokeServices, plan_ref: str
) -> ConfirmingPerson | None:
    """The caller as the person who confirms the plan themselves, or ``None``."""
    at_ms = _confirms_at(caller, surface, plan_ref)
    if at_ms is None:
        return None

    async def transition(**request: Any) -> Any:
        async with services.runtime.as_caller(caller) as client:
            return await client.control_leases.transition(**request)

    return ConfirmingPerson(
        _roles_of(caller),
        at_ms,
        transition,
        _standing(caller, surface, plan_ref),
        getattr(caller, "mfa_at_ms", None),
    )


#: Without sign-in only the page shows that a person acts; every other way is a program.
_LOCAL_STANDING = MappingProxyType({LOCAL_PAGE: PersonStanding.LOCAL})


def _standing(caller: RequestCaller, surface: Surface, plan_ref: str) -> PersonStanding:
    if isinstance(caller, AnonymousCaller):
        return _LOCAL_STANDING.get(caller.local_way, PersonStanding.PROGRAM)
    if _console_ready(caller, surface, plan_ref):
        return PersonStanding.CONSOLE
    return PersonStanding.SESSION


def _confirms_at(caller: RequestCaller, surface: Surface, plan_ref: str) -> int | None:
    """When the person confirmed the plan: on the console, or with this very request.

    Without sign-in the local person confirms a plan by sending it (ARBORA-IDENTITY-R004.6).
    What a program of theirs may confirm in this way, the plan judges by its effect.
    """
    if _console_ready(caller, surface, plan_ref):
        return confirmed_at(caller, plan_ref)
    here = any((caller.local_way, caller.in_person))
    return int(time.time() * 1000) if here else None


def _confirmed_by_themselves(op: Any, caller: RequestCaller) -> bool:
    """On the console, or by the one person of an installation without sign-in."""
    return any((op.confirm == Confirm.CONSOLE, caller.local_way))


async def _own_confirmation(call: Any) -> OpError | None:
    """Why a person's own confirmation on the page does not approve the plan they hold.

    ``None`` without one: then the plan waits for an approver as always.
    """
    op, caller, services = call.op, call.caller, call.services
    if not _confirmed_by_themselves(op, caller) or call.plan_ref is None:
        return None
    try:
        person = _confirming_person(caller, call.surface, services, call.plan_ref)
        if person is None:
            return None
        digest = services.registry.digest
        binding = await bound_plan(op, call.arguments, caller, digest, call.inner)
        gate = await _gate_now(op, call.arguments, services, binding)
        return cast(
            "OpError | None",
            await services.plans.confirm_own(
                call.plan_ref, binding, gate, person, session=caller.session
            ),
        )
    except Exception:
        logging.getLogger(__name__).warning("authority call failed", exc_info=True)
        return OpError("UNAVAILABLE", {"reason": "plan lease unavailable"})


async def _wait_for_an_approver(call: Any) -> Any:
    """How to ask whether the plan waits; ``None`` when its person answers right now."""
    answered = await answers_own_run(call)
    return None if answered else getattr(call.services.plans, "approval_wait", None)


async def approval_wait(call: Any) -> OpError | None:
    """Answer a plan still waiting for an approver without journaling a terminal outcome.

    What the person confirmed on the page counts first.

    The wait is retriable: the same ``plan_ref`` runs once an approver approves it
    (ARBORA-OPS-R918.3), so the refusal must not settle the effect journal.
    """
    refused = await _own_confirmation(call)
    if refused is not None:
        return refused
    wait = await _wait_for_an_approver(call)
    if wait is None:
        return None
    try:
        return await _what_it_waits_for(call, wait)
    except Exception:
        logging.getLogger(__name__).debug(
            "an unreadable lease is not a wait", exc_info=True
        )
        return OpError("UNAVAILABLE", {"reason": "plan lease unavailable"})


async def _what_it_waits_for(call: Any, wait: Any) -> OpError | None:
    who = call.caller
    found = await wait(call.plan_ref, who.tenant, who.principal, who.session)
    if not found:
        return None if found is None else _waiting(found)
    return await _under_another_rule(call) or _waiting(found)


async def _under_another_rule(call: Any) -> OpError | None:
    """Why no word can let this plan through any more: its approval rule was changed.

    A yes counts for the rule that it was asked under, so the plan would wait for good.
    While the rule can not be read, the plan waits.
    """
    services, params = call.services, call.arguments
    digest = services.registry.digest
    binding = await bound_plan(call.op, params, call.caller, digest, call.inner)
    gate = await gate_of_plan(call.op, params, services, binding)
    if gate is None:
        return None
    grant = await services.plans.grant_of(call.plan_ref, call.caller.tenant)
    return gate_refusal(grant, binding.as_issued(grant), gate)


def _waiting(found: Mapping[str, Any]) -> OpError:
    """A plan waits for a person, or only for an earlier call of the same tool to end."""
    if found.get("reason") != EARLIER_CALL_RUNS:
        return OpError("APPROVAL_REQUIRED", found)
    kept = {name: found[name] for name in ("reason", "next_step")}
    return OpError("CAPACITY_THROTTLED", kept)


def _on_the_page(caller: RequestCaller, surface: Surface) -> bool:
    """A person themselves on arbora's page; without sign-in the local page stands for one."""
    kinds = {"anonymous"} if isinstance(caller, AnonymousCaller) else {"human"}
    page = surface == Surface.CONSOLE and not caller.delegated
    return page and caller.principal_kind in kinds


def confirmed_at(caller: RequestCaller, plan_ref: str | None) -> int | None:
    """When the person confirmed ``plan_ref``, or entered a second factor in a session."""
    given = caller.confirmation
    if given is not None:
        return given.at_ms if given.plan_ref == plan_ref else None
    return caller.mfa_at_ms if caller.credential_kind == "session" else None


def _console_ready(
    caller: RequestCaller, surface: Surface, plan_ref: str | None
) -> bool:
    """Whether the person may see the held plan, or has just confirmed exactly it."""
    if not _on_the_page(caller, surface):
        return False
    return plan_ref is None or _is_recent(confirmed_at(caller, plan_ref))


def _is_recent(at_ms: int | None) -> bool:
    if at_ms is None:
        return False
    # The clock of the provider may be a little ahead.
    age_ms = int(time.time() * 1000) - at_ms
    return -_CLOCK_SKEW_MS <= age_ms <= MFA_FRESH_SECONDS * 1000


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
        and _fleet_binding_valid(op, decision)
    )


def _fleet_binding_valid(op: Any, decision: FleetCallDecision) -> bool:
    return _fleet_executor_valid(op, decision) and _by_call_valid(decision)


def _by_call_valid(decision: FleetCallDecision) -> bool:
    """Only a destructive tool called for the caller can be judged per call."""
    return decision.effect_by_call is False or (
        decision.effect_by_call is True
        and decision.effect == Effect.DESTRUCTIVE
        and decision.executor == Executor.CALLER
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


def _run_limits(
    op: Any, params: Mapping[str, Any], *, fleet_call: bool
) -> OpError | None:
    """What the agent run that makes this call may not do."""
    refused = refuse_host_read_in_run(op, inside_run=inside_agent_run())
    if refused is not None:
        return refused
    return _held_to_names(op, params, fleet_call=fleet_call)


def _held_to_names(
    op: Any, params: Mapping[str, Any], *, fleet_call: bool
) -> OpError | None:
    """The limits of the run around this call, then the tools of the run itself."""
    return require_within_limits(
        op, params, run_limits(), fleet_call=fleet_call
    ) or require_tool_allowed(op, params, run_tool_subset(), fleet_call=fleet_call)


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
    refused = await base_authority(op, caller, services)
    if refused is not None:
        return refused
    refused = _run_limits(op, params, fleet_call=decision is not None)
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
    op: Any,
    caller: RequestCaller,
    surface: Surface,
    config: Any,
    plan_ref: str | None = None,
) -> OpError | None:
    """Admin identity operations need the console and a fresh second factor.

    ARBORA-IDENTITY-R018.6. The exact scope is checked with every other scope
    before this runs. The age bound is ``identity.admin.mfa_max_age_seconds``.
    """
    if not (op.id.startswith("identity.") and "identity:admin" in op.scopes):
        return None
    if surface != Surface.CONSOLE:
        return OpError("CONSOLE_ORIGIN_REQUIRED")
    if _needs_no_factor(op, caller, plan_ref):
        return None
    limit = getattr(config, "identity_admin_mfa_max_age_seconds", 300)
    limit = min(900, max(60, int(limit))) if isinstance(limit, int) else 300
    if caller.mfa_at_ms is None:
        return OpError("MFA_STALE")
    age_ms = int(time.time() * 1000) - caller.mfa_at_ms
    return None if 0 <= age_ms <= limit * 1000 else OpError("MFA_STALE")
