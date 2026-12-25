"""Single operation chokepoint for MCP, HTTP, A2A, and console."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
from collections.abc import Awaitable, Callable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Any, cast

from pydantic import BaseModel

from arbora.access.person_clients import person_clients
from arbora.api.domain.fleet.admission_models import AdmissionRefused
from arbora.api.engine_refusals import UNSETTLED_REFUSALS
from arbora.api.errors import EngineRefusal, FleetRefusal
from arbora.api.invoke.action_class import (
    CALLED_TOOL_OPERATION,
    DIRECT_CALL_REQUIRED,
    action_class,
)
from arbora.api.invoke.admission_events import mark_admitted, observed
from arbora.api.invoke.agent_ref import bind_agent_ref
from arbora.api.invoke.attended import (
    attended_refusal,
    person_confirms,
    with_own_client,
)
from arbora.api.invoke.audit import (
    DISPATCH_TIMEOUT_SECONDS,
    EffectReservation,
    ReservationState,
    kept_outcome,
)
from arbora.api.invoke.audit_evidence import confirmation_evidence, result_evidence
from arbora.api.invoke.autonomy import (
    is_uncalibrated,
    require_autonomy_clearance,
)
from arbora.api.invoke.call_keys import derived_fleet_key, own_key, usable_key
from arbora.api.invoke.changed_connector import ask_which_release
from arbora.api.invoke.executor import (
    execution_context,
)
from arbora.api.invoke.fault_causes import cause_classes
from arbora.api.invoke.hooks import HookOutcome, HookRecord
from arbora.api.invoke.inner_calls import (
    ApprovedInner,
    InnerCall,
    InnerPlan,
    NestedCall,
    gate_key,
    nested_key,
)
from arbora.api.invoke.local_effect import local_effective_op
from arbora.api.invoke.milder_effect import as_approved, changed_meanwhile
from arbora.api.invoke.open_calls import Called
from arbora.api.invoke.personal_acts import content_refusal
from arbora.api.invoke.pipeline_authority import (
    _base_authority,
    _effect,
    _effect_authority_valid,
    _plan_gated,
    _refresh,
    _valid_fleet_decision,
    approval_wait,
    authorize,
    console_gate,
    shows_held_plan,
    split_envelope,
)
from arbora.api.invoke.pipeline_services import (
    FleetCallDecision,
    InvokeServices,
    _valid_key,
)
from arbora.api.invoke.plan import bind_plan
from arbora.api.invoke.plan_arguments import with_planned_arguments
from arbora.api.invoke.privacy import PERSISTED_FIELDS, mask_persisted_arguments
from arbora.api.invoke.raised_refusals import (
    OperationRefused,
    settled_refusal,
    typed_refusal,
)
from arbora.api.invoke.recommendation_gate import gate_result
from arbora.api.invoke.refusal_fix import names_the_fix
from arbora.api.invoke.run_requests import run_clears, with_run_rule
from arbora.api.invoke.screening import (
    ContentOrigin,
    ContentScreenVerdict,
    ScreenOutcome,
    redact_result,
    screen_params,
    screen_result,
    screen_settings,
    screening_fields,
)
from arbora.api.invoke.steps import (
    RequestCaller,
    freeze_claims,
    validate_params,
)
from arbora.api.invoke.tool_questions import about_every_tool
from arbora.api.registry import (
    AuditClass,
    Effect,
    Idempotency,
    Surface,
)
from arbora.core.claims import claim_values, params_digest
from arbora.core.connector_calls import connector_asked, connector_mark
from arbora.core.fleet_errors import ToolNotCallable
from arbora.security.audit_event import audit_event
from arbora.security.operation_result import OpError, OpResult

_logger = logging.getLogger(__name__)


def _request_caller(
    op: Any,
    caller: RequestCaller,
    *,
    idempotency_key: str | None,
    plan_ref: str | None,
) -> RequestCaller | OpError:
    """Use one audit/journal identity for retries of the same authorized call.

    The effect owner binds payload and authority digests to this ID, rejecting
    a changed binding. Including them in the ID would permit a second reservation.
    """

    if plan_ref is not None:
        source = ("plan", plan_ref)
    elif idempotency_key is not None:
        if not _valid_key(idempotency_key):
            return OpError("INVALID_ARGUMENT", {"field": "idempotency_key"})
        source = ("key", idempotency_key)
    elif op.effect == Effect.READ:
        source = ("read", secrets.token_hex(16))
    else:
        return OpError("INVALID_ARGUMENT", {"field": "idempotency_key"})
    return replace(
        caller, request_id=effect_key(caller.tenant, caller.principal, op.id, *source)
    )


def effect_key(tenant: str, principal: str, op_id: str, *source: str) -> str:
    """The journal key of one call; for a confirmed one ``source`` names its plan."""
    raw = json.dumps(
        [tenant, principal, op_id, *source], ensure_ascii=False, separators=(",", ":")
    ).encode()
    return hashlib.sha256(raw).hexdigest()


def may_change(op: Any) -> bool:
    """Whether the operation is no read by its declaration, or a connector call."""
    return bool(op.effect != Effect.READ or op.id == "fleet.call")


def _refused_effect(exc: OperationRefused, not_ready: Mapping[str, Any]) -> OpError:
    if exc.code == "UNAVAILABLE":
        return OpError("UNAVAILABLE", {**not_ready, **exc.details})
    if exc.details.get("reason") == DIRECT_CALL_REQUIRED:
        return OpError(exc.code, exc.details)
    _logger.warning("fleet effect authority refused fleet.call: %s", exc.code)
    return OpError("UNAVAILABLE", {"reason": "fleet effect authority unavailable"})


def _unresolved_effect(exc: Exception) -> OpError:
    """The refusal of a fleet call whose effect could not be decided."""
    if isinstance(exc, ToolNotCallable):
        return OpError("UNKNOWN_TOOL")
    return OpError("UNAVAILABLE", {"reason": "fleet effect authority unavailable"})


async def _effective_op(
    op: Any,
    params: Mapping[str, Any],
    caller: RequestCaller,
    services: InvokeServices,
) -> tuple[Any, FleetCallDecision | None] | OpError:
    if op.id != CALLED_TOOL_OPERATION:
        return local_effective_op(op, params), None
    if services.fleet_effect is None:
        return OpError("UNAVAILABLE", {"reason": "fleet effect authority unavailable"})
    import asyncio

    from arbora.api.mcp.discovery import (
        discovery_budget_s,
        not_ready_detail,
        out_of_time_detail,
    )

    try:
        resolved = await asyncio.wait_for(
            services.fleet_effect(op, params, caller),
            timeout=discovery_budget_s(services.config),
        )
    except TimeoutError:
        # A fleet still coming up answers fast and typed (ARBORA-FLEET-R062).
        return OpError("UNAVAILABLE", out_of_time_detail())
    except OperationRefused as exc:
        return _refused_effect(exc, not_ready_detail())
    except Exception as exc:  # refused closed; the cause is logged
        _logger.warning(
            "fleet effect authority refused fleet.call: %s",
            type(exc).__name__,
            exc_info=True,
        )
        return _unresolved_effect(exc)
    if isinstance(resolved, FleetCallDecision):
        if not _valid_fleet_decision(op, resolved):
            return OpError("UNAVAILABLE", {"reason": "invalid fleet authority"})
        updated = op.model_copy(
            update={
                "effect": resolved.effect,
                "confirm": resolved.confirm,
                "principals": resolved.principals,
                "executor": resolved.executor,
                "scopes": op.scopes | resolved.required_scopes,
                "executor_scopes": resolved.executor_scopes,
                "secret_arguments": resolved.secret_arguments,
                "fixed_values": resolved.fixed_values,
                "definition": resolved.definition,
                "built_in_rule": resolved.built_in_rule,
                "only_a_person": resolved.only_a_person,
                "pays": resolved.pays,
                "free_in_run": resolved.free_in_run,
            }
        )
        return updated, resolved
    return OpError("UNAVAILABLE", {"reason": "invalid fleet effect authority"})


async def _recheck(
    op: Any,
    params: Mapping[str, Any],
    caller: RequestCaller,
    services: InvokeServices,
    decision: FleetCallDecision | None,
) -> OpError | None:
    """Invalidate checks if awaited authority/client/metadata work changed facts."""
    refused = await authorize(op, params, caller, services, decision)
    if refused is not None:
        return refused
    if decision is not None:
        current = await _effective_op(
            services.registry.get(op.id), params, caller, services
        )
        if isinstance(current, OpError):
            return current
        moved = changed_meanwhile(decision, current[1])
        if moved is not None:
            return moved
    refreshed = await _refresh(caller, services)
    return refreshed if isinstance(refreshed, OpError) else None


async def _dispatch(
    op: Any,
    params: Mapping[str, Any],
    caller: RequestCaller,
    services: InvokeServices,
    idempotency_key: str | None,
    decision: FleetCallDecision | None,
    audit_ref: str = "",
    surface: str = "",
    envelope: Mapping[str, Any] = MappingProxyType({}),
    approved: tuple[ApprovedInner | None, ApprovedInner | None] = (None, None),
) -> Any:
    async with execution_context(
        op,
        caller,
        services.runtime,
        idempotency_key,
        decision,
        services.registry.digest,
    ) as context:
        refused = await _recheck(op, params, caller, services, decision)
        if refused is not None:
            raise OperationRefused(refused.code, refused.details)
        # Keep the verified invocation bundle attached to the context.  This
        # is deliberately added after the recheck so a composite cannot reuse
        # an unverified or stale services object as authority.
        context = replace(
            context,
            operation_services=services,
            audit_ref=audit_ref,
            surface=surface,
            envelope=MappingProxyType(dict(envelope)),
            inner=approved[0],
            covered_by=approved[1],
        )
        return await services.runtime.dispatch(op, params, context)


def _journal_binding(
    op: Any,
    params: Mapping[str, Any],
    caller: RequestCaller,
    services: InvokeServices,
    decision: FleetCallDecision | None,
) -> str:
    binding = bind_plan(op, params, caller, services.registry.digest).as_grant()
    # The same call with the same key is one call, whichever run repeats it.
    del binding["asked_by_run"]
    _bind_browser_origin(binding, op, caller)
    binding["authority"] = params_digest(
        {
            "scopes": sorted(caller.effective_scopes),
            "executor_scopes": sorted(op.executor_scopes),
            "principal_kind": caller.principal_kind,
            "delegated": caller.delegated,
            "executor": op.executor.value,
            "subject": decision.subject_id if decision else None,
        }
    )
    return params_digest(binding)


def _bind_browser_origin(
    binding: dict[str, str], op: Any, caller: RequestCaller
) -> None:
    """Extend only attended browser journal identity with its trusted origin."""
    if op.id == "browser.request_call":
        from arbora.run_origin import browser_request_origin_binding

        binding["browser_origin"] = browser_request_origin_binding(caller.session)


@dataclass(frozen=True, slots=True)
class _Call:
    """One authorized request after validation and effective-operation resolution."""

    op: Any
    arguments: Mapping[str, Any]
    caller: RequestCaller
    surface: Surface
    services: InvokeServices
    decision: FleetCallDecision | None
    plan_ref: str | None
    idempotency_key: str | None
    resolved_from_intent: bool
    hook_records: tuple[HookRecord, ...] = ()
    hooks_enabled: bool = True
    #: The caller asked for a plan on this write (ARBORA-OPS-R007.3).
    require_plan: bool = False
    #: Digests, policy names and field names the admission gate recorded.
    admission_evidence: Mapping[str, str] = field(default_factory=dict)
    #: The declared envelope fields, separated from the params before hashing.
    envelope: Mapping[str, Any] = field(default_factory=dict)
    #: Whether the plan reference confirms the call: a run's own one does only when a
    #: person decides about it (ARBORA-OPS-R867.14).
    plan_counts: bool = True
    #: A handler of this process makes the call (ARBORA-OPS-R918.20).
    nested: bool = False
    #: The consumed plan of the outer operation that covers exactly this call.
    covered_by: ApprovedInner | None = None
    #: The inner call that the plan of this operation covers.
    inner: InnerPlan | None = None

    @property
    def action_class(self) -> str:
        """What every gate of this call decides about (ARBORA-OPS-R867.4)."""
        return action_class(self.op.id, self.arguments)

    @property
    def needs_plan(self) -> bool:
        return _plan_gated(self.op, self.resolved_from_intent, self.require_plan)

    @property
    def plans_itself(self) -> bool:
        return self.covered_by is None and self.needs_plan

    @property
    def key_usable(self) -> bool:
        """Whether the key, if any, is one that this kind of caller may send."""
        usable = own_key if self.nested else usable_key
        return usable(self.idempotency_key)

    @property
    def plan_approved(self) -> bool:
        """An approved plan covers this call, its own or the outer operation's."""
        return self._own_plan_counts or self.covered_by is not None

    @property
    def _own_plan_counts(self) -> bool:
        return self.plan_ref is not None and self.plan_counts

    @property
    def reads_again(self) -> bool:
        """A connector call that reads, asks nobody and names no key (ARBORA-OPS-R036.7).

        It has no effect to settle and nothing to replay it by, so it is recorded in the
        audit only.
        """
        keyless = self.idempotency_key is None and not self.plan_approved
        return self.op.effect == Effect.READ and keyless and not self.needs_plan

    @property
    def external_replay(self) -> bool:
        """Whether the effect journal settles this call's replay.

        An operation the engine replays by key keeps that owner for an ordinary call.
        A plan-gated call needs the journal as well, because a consumed plan cannot
        prove its effect completed (ARBORA-OPS-R867.2).
        """
        services = self.services
        if self.op.id in services.external_effect_operations:
            return True
        return (
            self.needs_plan
            and services.effects is not None
            and self.op.id in services.native_idempotency
        )

    @property
    def native_replay(self) -> bool:
        return self.op.id in self.services.native_idempotency and not self.needs_plan

    @property
    def reserves_effect(self) -> bool:
        """Whether the effect journal holds the call, unless the engine replays it."""
        return not (self.native_replay or self.reads_again)

    @property
    def governed(self) -> bool:
        """Audited and settled by its record; so is a read that a person confirmed."""
        return may_change(self.op) or self.needs_plan

    async def effect(self, plan_ref: str | None) -> OpError | OpResult | None:
        return await _effect(
            self.op,
            self.arguments,
            self.caller,
            self.surface,
            self.services,
            plan_ref=plan_ref,
            gated=self.plans_itself,
            inner=self.inner,
        )

    @property
    def approved_inner(self) -> ApprovedInner | None:
        """What the handler may hand on to its inner call, once the plan is consumed."""
        if self.inner is None or self.plan_ref is None:
            return None
        return ApprovedInner(
            self.plan_ref,
            bind_plan(
                self.op,
                self.arguments,
                self.caller,
                self.services.registry.digest,
                self.inner,
            ),
            gate_key(self.op, self.op.id, self.inner.as_text()),
            self.inner,
        )


#: What a failed record adds to its error: the marker only when the effect took place.
#: Nobody knows whether such a call ran.
_LOST = frozenset({"INDETERMINATE", "TIMEOUT"})
_APPLIED_DETAIL: Mapping[bool, Mapping[str, bool]] = MappingProxyType(
    {True: {"effect_applied": True}, False: {}}
)


async def _record(
    call: _Call,
    audit_ref: str,
    reservation: EffectReservation | None,
    result: OpResult | OpError,
    evidence: Mapping[str, str] | None = None,
    *,
    applied: bool = False,
) -> OpResult | OpError:
    """Record the outcome. ``applied`` says that the operation's effect took place, so a
    failed record tells the caller that and does not invite a repeat."""
    services = call.services
    try:
        if audit_ref:
            await services.audit_write(
                audit_event(
                    call.op,
                    call.arguments,
                    call.caller,
                    call.surface,
                    result.code,
                    audit_ref,
                    evidence=_evidence(
                        call,
                        {
                            **(evidence or {}),
                            **result_evidence(
                                call.op.id, call.arguments, result, call.caller
                            ),
                        },
                    ),
                ),
                call.op.audit,
                call.caller,
            )
        await _end_entry(services.effects, reservation, result)
    except Exception:
        _logger.warning(
            "operation %s outcome record failed (%s)",
            call.op.id,
            call.caller.request_id,
            exc_info=True,
        )
        return OpError(
            "INDETERMINATE", {"audit_ref": audit_ref, **_APPLIED_DETAIL[applied]}
        )
    return _with_audit_ref(result, audit_ref)


async def _end_entry(
    effects: Any, reservation: EffectReservation | None, result: OpResult | OpError
) -> None:
    """Write how the call ended; a lost answer leaves the entry open for a person."""
    if reservation is None:
        return
    if result.code in _LOST:
        await effects.lose(reservation.reference)
        return
    await effects.complete(reservation.reference, kept_outcome(result))


def _took_effect(call: _Call, outcome: OpResult | OpError) -> bool:
    """Whether a dispatched operation succeeded and was no read."""
    return isinstance(outcome, OpResult) and call.op.effect != Effect.READ


def _with_audit_ref(result: OpResult | OpError, audit_ref: str) -> OpResult | OpError:
    """A recorded success carries the audit reference of its own call.

    ``_record`` is the one place the audit entry is written, so it is the one
    place its reference is attached: every in-process caller (plan steps
    included) reads ``details['audit_ref']``. The effect journal stored the
    bare result first, so a replay is stamped with the replaying call's own
    reference.
    """
    if not audit_ref or not isinstance(result, OpResult):
        return result
    return replace(result, details={**result.details, "audit_ref": audit_ref})


def _class_evidence(call: _Call) -> dict[str, str]:
    """The called tool of a connector call, for the audit entry (ARBORA-OPS-R867.4)."""
    judged = call.action_class
    return {} if judged == call.op.id else {"action_class": judged}


def _release_evidence(decision: FleetCallDecision | None) -> dict[str, str]:
    """The mark of a connector whose release is not proven (ARBORA-FLEET-R101.27)."""
    return {"release": decision.release} if decision and decision.release else {}


def _client_evidence(call: _Call) -> dict[str, str]:
    """The client of a person's own decision (ARBORA-OPS-R918.27)."""
    return {"client": call.caller.client} if call.caller.client else {}


def _evidence(call: _Call, extra: Mapping[str, str] | None) -> dict[str, str]:
    """Counts and identifiers only: screening fields and the hook decisions."""
    named = {
        **_class_evidence(call),
        **_client_evidence(call),
        **_release_evidence(call.decision),
        **confirmation_evidence(call.caller),
    }
    merged = {**named, **call.admission_evidence, **(extra or {})}
    if call.hook_records and "hooks" not in merged:
        merged["hooks"] = json.dumps(
            [record.as_json() for record in call.hook_records], separators=(",", ":")
        )
    return merged


def _arguments(
    op: Any, params: Mapping[str, Any], services: InvokeServices
) -> Mapping[str, Any] | OpError:
    validated = validate_params(op, params, services.schema_validate)
    if isinstance(validated, OpError):
        return validated
    plain = (
        validated.model_dump(mode="json")
        if isinstance(validated, BaseModel)
        else validated
    )
    masked = mask_persisted_arguments(op.id, plain)
    if masked is None:
        return OpError("INVALID_ARGUMENT", {"field": PERSISTED_FIELDS[op.id][0]})
    try:
        arguments = freeze_claims(masked)
        params_digest(arguments)
    except (TypeError, ValueError):
        return OpError("INVALID_ARGUMENT")
    return arguments


async def _asked_arguments(
    op: Any,
    params: Mapping[str, Any],
    caller: RequestCaller | None,
    services: InvokeServices,
    plan_ref: str | None,
) -> Mapping[str, Any] | OpError:
    """The validated arguments, completed from the caller's own plan (R867.22)."""
    found = await with_planned_arguments(op, params, caller, services.plans, plan_ref)
    return found if isinstance(found, OpError) else _arguments(op, found, services)


async def _resolve(
    op: Any,
    arguments: Mapping[str, Any],
    caller: RequestCaller | None,
    services: InvokeServices,
) -> tuple[Any, RequestCaller, FleetCallDecision | None] | OpError:
    refreshed = await _refresh(caller, services)
    if isinstance(refreshed, OpError):
        return refreshed
    # Base scopes/principals apply even to fleet metadata resolution.
    refused = await _base_authority(op, refreshed, services)
    if refused is not None:
        return refused
    effective = await _effective_op(op, arguments, refreshed, services)
    if isinstance(effective, OpError):
        return effective
    effective_op, decision = effective
    refused = await authorize(effective_op, arguments, refreshed, services, decision)
    if refused is not None:
        return refused
    return effective_op, refreshed, decision


def _reference_refusal(call: _Call) -> OpError | None:
    """A malformed idempotency key, or a plan reference this call cannot use."""
    if not call.key_usable:
        return OpError("INVALID_ARGUMENT", {"field": "idempotency_key"})
    plan_ref = call.plan_ref
    if plan_ref is not None and (
        not isinstance(plan_ref, str) or not plan_ref or not call.plans_itself
    ):
        return OpError("PLAN_MISMATCH")
    return None


_READ_HAS_NO_PLAN = (
    "this call only reads, so there is no plan; call it again without require_plan"
)


def _request_refusal(call: _Call) -> OpError | None:
    refused = _reference_refusal(call)
    if refused is not None:
        return refused
    if call.require_plan and call.op.effect == Effect.READ:
        # A plan has no effect to confirm on a read (ARBORA-OPS-R007.3).
        return OpError(
            "INVALID_ARGUMENT", {"field": "require_plan", "reason": _READ_HAS_NO_PLAN}
        )
    if call.plans_itself and not call.external_replay:
        # OperationIdentity replays only by resubmitting the mutation. It cannot
        # prove whether a consumed confirmation already reached that owner. A
        # post-consumption retry must never become a new, unconfirmed effect.
        # Require an existing qualified replay/confirmation coordinator; never
        # create a Arbora ledger or assume a consumed plan means completion.
        return OpError(
            "UNAVAILABLE", {"reason": "confirmed replay authority unavailable"}
        )
    return None


def _missing_idempotency_key(call: _Call) -> bool:
    op = call.op
    return (
        op.effect == Effect.WRITE
        and op.idempotency != Idempotency.NATURAL
        and not call.idempotency_key
        and not call.plan_ref
    )


def _person_gate(call: _Call) -> OpError | None:
    config = call.services.config
    held = console_gate(call.op, call.caller, call.surface, config, call.plan_ref)
    return held or _act_refusal(call.op.id, call.arguments, call)


def _act_refusal(op_id: str, given: Mapping[str, Any], call: _Call) -> OpError | None:
    """What nobody sends, then what only the person does on their own page."""
    refused = content_refusal(op_id, given, call.services.registry)
    return refused or _unattended(op_id, given, call)


def _unattended(op_id: str, given: Mapping[str, Any], call: _Call) -> OpError | None:
    if shows_held_plan(call.op, call.plan_ref):
        return None
    return attended_refusal(op_id, given, call.caller, call.services.config)


def _lacks_replay_owner(call: _Call) -> bool:
    if not call.governed or call.reads_again:
        return False
    return not call.native_replay and not call.external_replay


def _execution_refusal(call: _Call) -> OpError | None:
    gate = _person_gate(call)
    if gate is not None:
        return gate
    if _missing_idempotency_key(call):
        return OpError("INVALID_ARGUMENT", {"field": "idempotency_key"})
    if _lacks_replay_owner(call):
        # A governed write needs a replay owner: an ops module's
        # NATIVE_IDEMPOTENCY entry or the external effect journal.
        return OpError("UNAVAILABLE", {"reason": "durable effect owner unavailable"})
    return None


async def _admission_gate(call: _Call) -> Mapping[str, str] | OpError:
    """Admit a skill or workflow before any effect or plan (ARBORA-FLEET-R034.3, R034.9)."""
    gate = call.services.admission
    try:
        evidence = dict(gate.evaluate(call.op.id, call.arguments).evidence)
        bound = await gate.evaluate_bound(
            call.op.id, call.arguments, call.caller, call.services.policy_gate
        )
        return {**evidence, **bound.evidence}
    except AdmissionRefused as refusal:
        return OpError(refusal.code, refusal.detail, source="arbora")


async def _confirmation_gate(call: _Call) -> OpError | OpResult | None:
    """Refuse malformed requests, or answer an unconfirmed plan with a preview."""
    refused = _request_refusal(call)
    if refused is not None:
        return refused
    if call.plans_itself and call.plan_ref is None:
        preview = await call.effect(None)
        assert preview is not None
        return preview
    refused = _execution_refusal(call)
    if refused is not None:
        return refused
    cleared = await _cleared(call, call.plan_approved)
    if cleared is not None or call.plan_ref is None:
        return cleared
    return await _plan_not_usable(call)


async def _plan_not_usable(call: _Call) -> OpError | None:
    """Refuse what does not fit the plan, or waits, before anything is written for it.

    The plan is the key of the one audit reservation and journal entry of its call. A
    refused attempt must not take them from the call that was approved
    (ARBORA-OPS-R009.16).
    """
    waits = await approval_wait(call)
    if waits is not None:
        return waits
    refused = _before_use(await _live_plan_refusal(call))
    return await ask_which_release(refused, call.arguments, call.inner)


def _before_use(refused: OpError | None) -> OpError | None:
    """The refusal of a plan that nobody has used yet: one for a used plan names no reason."""
    if refused is None or _is_mismatch(refused):
        return refused and OpError("PLAN_MISMATCH")
    return refused if refused.details.get("reason") else None


async def _cleared(call: _Call, approved: bool) -> OpError | None:
    """What the engine's verdict still asks for, after everything that answers it."""
    refusal = await require_autonomy_clearance(
        call.services.autonomy,
        op_id=call.action_class,
        tenant=call.caller.tenant,
        is_read=call.op.effect == Effect.READ,
        plan_approved=approved,
        irreversible=call.op.effect == Effect.DESTRUCTIVE,
    )
    return _standing_clears(call, run_clears(call, _decision_clears(call, refusal)))


async def _is_held(call: _Call) -> bool:
    return await _cleared(call, approved=False) is not None


def _decision_clears(call: _Call, refusal: OpError | None) -> OpError | None:
    """Lift that one hold where a person's own request is the confirmation already.

    That is a decision about an approval, or one of the few things that people do for
    themselves. Every other refusal stays, an unreadable verdict too (ARBORA-OPS-R867.5).
    """
    if not is_uncalibrated(refusal):
        return refusal
    config = call.services.config
    if not person_confirms(call.op.id, call.arguments, call.caller, config):
        return refusal
    cast(dict, call.admission_evidence)["confirmed_by"] = "person"
    return None


def _standing_clears(call: _Call, refusal: OpError | None) -> OpError | None:
    """Lift the cold engine's ``uncalibrated`` hold for a caller with a standing grant.

    Only that one hold is lifted (ARBORA-OPS-R867.3); the grant is audit evidence.
    """
    standing = call.services.standing
    if standing is None or not is_uncalibrated(refusal):
        return refusal
    grant = standing.grant_for(call.op.id, call.caller.principal)
    if grant is None:
        return refusal
    cast(dict, call.admission_evidence)["standing_authorization"] = grant.id
    return None


def _journal_key(call: _Call) -> str | None:
    if call.idempotency_key is None and call.op.idempotency == Idempotency.NATURAL:
        return "natural:" + params_digest(call.arguments)
    return call.idempotency_key


async def _bind_caller(call: _Call) -> RequestCaller | OpError:
    caller = call.caller
    if call.governed:
        bound = _request_caller(
            call.op,
            caller,
            idempotency_key=_journal_key(call),
            plan_ref=call.plan_ref,
        )
        if isinstance(bound, OpError):
            return bound
        caller = bound
    # Refresh after potentially blocking subject/PDP operations, before durable
    # reservation. Changed authority never silently consumes a prior plan.
    refreshed = await _refresh(caller, call.services)
    if isinstance(refreshed, OpError):
        return refreshed
    return caller if refreshed == caller else OpError("UNAUTHENTICATED")


async def _audit_preflight(call: _Call) -> str | OpError:
    """Reserve the audit entry of a governed call.

    The engine closes a reservation only for an outcome with the same evidence, so
    the reservation carries everything that is known before the call runs.
    """
    op = call.op
    if op.audit == AuditClass.NONE:
        return OpError("UNAVAILABLE", {"reason": "audit class unavailable"})
    unavailable = OpError("UNAVAILABLE", {"reason": "audit reservation unavailable"})
    try:
        audit_ref = await call.services.audit_preflight(
            audit_event(
                op,
                call.arguments,
                call.caller,
                call.surface,
                "PENDING",
                evidence=_evidence(call, None),
            ),
            op.audit,
            call.caller,
        )
    except Exception as failure:
        # The engine's wire code is a closed identifier, not free text, so it is
        # logged beside the redacted exception (the cause of a refusal is otherwise
        # unreadable in the log).
        _logger.warning(
            "audit reservation failed for %s (%s) engine_code=%s",
            op.id,
            call.caller.request_id,
            getattr(failure, "code", None) or type(failure).__name__,
            exc_info=True,
        )
        return unavailable
    return audit_ref if isinstance(audit_ref, str) and audit_ref else unavailable


async def _reserve_effect(call: _Call) -> EffectReservation | OpError:
    """Revalidate native origin after audit I/O, before accessing the journal."""
    refused = _browser_replay_refusal(call)
    if refused is not None:
        return refused
    return await _reserve_journal_entry(call)


def _called(call: _Call) -> Called:
    """The call as its entry names it; an inner call runs under the plan of the outer one."""
    who, outer = call.caller, call.covered_by
    plan_ref = str(call.plan_ref or getattr(outer, "plan_ref", ""))
    return Called(who.tenant, who.principal, call.action_class, plan_ref)


async def _reserve_journal_entry(call: _Call) -> EffectReservation | OpError:
    """Acquire or read the effect owner's durable reservation."""
    services = call.services
    assert services.effects is not None
    unavailable = OpError("UNAVAILABLE", {"reason": "effect reservation unavailable"})
    try:
        reservation = await services.effects.reserve(
            call.caller.request_id,
            _journal_binding(
                call.op, call.arguments, call.caller, services, call.decision
            ),
            _called(call),
        )
    except Exception:
        _logger.warning(
            "effect reservation failed for %s (%s)",
            call.op.id,
            call.caller.request_id,
            exc_info=True,
        )
        return unavailable
    if not isinstance(reservation, EffectReservation) or not reservation.reference:
        return unavailable
    return reservation


async def _taken_over(
    call: _Call, reservation: EffectReservation | OpError
) -> EffectReservation | OpError:
    """The entry of an attempt that ended before it used its plan (ARBORA-OPS-R009.17).

    A stop or a crash there left the entry taken for ever, and a call that a person had
    approved could not go out. The unused plan proves that nothing was sent.
    """
    if isinstance(reservation, OpError) or call.plan_ref is None:
        return reservation
    if reservation.state != ReservationState.PENDING:
        return reservation
    if await _live_plan_refusal(call) is not None:
        return reservation
    services = call.services
    assert services.effects is not None
    try:
        return await services.effects.take_over(
            call.caller.request_id,
            _journal_binding(
                call.op, call.arguments, call.caller, services, call.decision
            ),
        )
    except Exception:
        _logger.warning("the entry of %s stays taken", call.op.id, exc_info=True)
        return reservation


def _browser_replay_refusal(call: _Call) -> OpError | None:
    if call.op.id != "browser.request_call":
        return None
    from arbora.run_origin import browser_request_origin_binding

    try:
        browser_request_origin_binding(call.caller.session)
    except PermissionError:
        return OpError("UNAUTHENTICATED")
    return None


async def _replay_completed(
    call: _Call, audit_ref: str, outcome: OpResult | OpError
) -> OpResult | OpError:
    refused = await _recheck(
        call.op, call.arguments, call.caller, call.services, call.decision
    )
    if refused is not None:
        return refused
    return await _record_authorized_replay(call, audit_ref, outcome)


async def _record_authorized_replay(
    call: _Call, audit_ref: str, outcome: OpResult | OpError
) -> OpResult | OpError:
    """Keep origin live across the audit write before releasing a cached result."""
    refused = _browser_replay_refusal(call)
    if refused is not None:
        return refused
    recorded = await _record(
        call, audit_ref, None, outcome, applied=_took_effect(call, outcome)
    )
    # Audit writes may await I/O while the originating call is revoked.
    return _browser_replay_refusal(call) or recorded


Reserved = tuple[str, EffectReservation | None]


async def _reserve(call: _Call) -> Reserved | OpResult | OpError:
    """Reserve durable audit and effect ownership, or replay a completed effect."""
    refused = _browser_replay_refusal(call)
    if refused is not None:
        return refused
    return await _reserve_authorized_call(call)


async def _unacquired(
    call: _Call, audit_ref: str, reservation: EffectReservation
) -> OpError:
    _logger.warning(
        "operation %s effect not acquired: state=%s (%s)",
        call.op.id,
        reservation.state,
        call.caller.request_id,
    )
    code = (
        "INDETERMINATE"
        if reservation.state == ReservationState.PENDING
        else "INVALID_ARGUMENT"
    )
    if reservation.state == ReservationState.CONFLICT:
        code = await _conflict_code(call)
    return OpError(code, {"audit_ref": audit_ref})


#: What a conflict in the journal can come from beside a key that was used before.
_PLAN_CONFLICTS: Mapping[str, str] = MappingProxyType(
    {code: code for code in ("PLAN_MISMATCH", "UNAVAILABLE")}
)


async def _conflict_code(call: _Call) -> str:
    """The code of a call whose key has another request.

    A plan reference keys the journal, so a changed request under a plan that is
    still live is a changed plan binding, not a replayed key. A plan that can not
    be read says neither, so the call is refused as unavailable.
    """
    refused = await _live_plan_refusal(call)
    return _PLAN_CONFLICTS.get(getattr(refused, "code", ""), "INVALID_ARGUMENT")


def _is_mismatch(refused: OpError) -> bool:
    return refused.code == "PLAN_MISMATCH"


async def _live_plan_refusal(call: _Call) -> OpError | None:
    """Why the plan does not fit this call; one with a reason is of a plan never used."""
    if call.plan_ref is None:
        return None
    binding = bind_plan(
        call.op, call.arguments, call.caller, call.services.registry.digest, call.inner
    )
    try:
        _, refusal = await call.services.plans.validate(call.plan_ref, binding)
    except Exception:
        _logger.warning("the plan of a call can not be read", exc_info=True)
        return OpError("UNAVAILABLE", {"reason": "the plan can not be read"})
    return cast("OpError | None", refusal)


async def _reserve_authorized_call(call: _Call) -> Reserved | OpResult | OpError:
    """Reserve audit, then acquire the effect or return its authorized replay."""
    if not call.governed:
        mark_admitted()
        return "", None
    audit_ref = await _audit_preflight(call)
    if isinstance(audit_ref, OpError):
        return audit_ref
    mark_admitted()
    if not call.reserves_effect:
        return audit_ref, None
    reservation = await _taken_over(call, await _reserve_effect(call))
    if isinstance(reservation, OpError):
        return reservation
    if reservation.state == ReservationState.COMPLETED and isinstance(
        reservation.outcome, (OpResult, OpError)
    ):
        return await _replay_completed(call, audit_ref, reservation.outcome)
    if reservation.state != ReservationState.ACQUIRED:
        return await _unacquired(call, audit_ref, reservation)
    return audit_ref, reservation


def _unsettled(call: _Call, audit_ref: str, ungoverned_code: str) -> OpError:
    return OpError(
        "INDETERMINATE" if call.governed else ungoverned_code,
        {"audit_ref": audit_ref} if audit_ref else {},
    )


def _with_handle(refusal: OpError, audit_ref: str) -> OpError:
    """A lost answer names the audit entry with which a person checks the target."""
    if not audit_ref or refusal.code not in _LOST:
        return refusal
    return replace(refusal, details={**refusal.details, "audit_ref": audit_ref})


def _refused_dispatch(call: _Call, audit_ref: str, refusal: OpError) -> OpError:
    """The refusal, unless the engine's store failed under a write: then nobody knows."""
    refusal = _with_handle(refusal, audit_ref)
    if call.governed and refusal.code in UNSETTLED_REFUSALS:
        _logger.warning("the engine's store failed under %s: %s", call.op.id, refusal)
        return _unsettled(call, audit_ref, refusal.code)
    return refusal


async def _dispatch_outcome(call: _Call, audit_ref: str) -> OpResult | OpError:
    dispatch_key = ("plan:" + call.plan_ref) if call.plan_ref else call.idempotency_key
    try:
        value = await asyncio.wait_for(
            _dispatch(
                call.op,
                call.arguments,
                call.caller,
                call.services,
                dispatch_key,
                call.decision,
                audit_ref,
                call.surface.value,
                call.envelope,
                (call.approved_inner, call.covered_by),
            ),
            timeout=DISPATCH_TIMEOUT_SECONDS,
        )
    except (OperationRefused, EngineRefusal, FleetRefusal) as exc:
        return _refused_dispatch(call, audit_ref, typed_refusal(exc))
    except TimeoutError:
        _logger.warning(
            "operation %s dispatch timed out after %ss (%s)",
            call.op.id,
            DISPATCH_TIMEOUT_SECONDS,
            call.caller.request_id,
        )
        return _unsettled(call, audit_ref, "TIMEOUT")
    except Exception as exc:
        refused = settled_refusal(exc)
        if refused is not None:
            return _refused_dispatch(call, audit_ref, refused)
        _logger.warning(
            "operation %s dispatch failed (%s): causes=%s",
            call.op.id,
            call.caller.request_id,
            cause_classes(exc),
            # The text of a connector's failure can hold a secret (ARBORA-OPS-R918.28).
            exc_info=not connector_asked(),
        )
        return _unsettled(call, audit_ref, "INTERNAL")
    return OpResult(value=value)


def _screen_params_refusal(call: _Call) -> tuple[OpError, dict[str, str]] | None:
    """Screen open-web params of a long-term memory write before the effect."""
    if (
        call.op.id != "memory.write"
        or call.arguments.get("content_origin") != ContentOrigin.OPEN_WEB.value
    ):
        return None
    outcome = screen_params(call.arguments, screen_settings(call.services.config))
    if outcome.verdict == ContentScreenVerdict.CLEAN:
        return None
    return (
        OpError(
            "UNSCREENED_MEMORY_WRITE",
            {"finding_classes": list(outcome.finding_classes)},
        ),
        screening_fields(outcome, 0),
    )


def _screen_outcome(
    call: _Call, result: OpResult | OpError
) -> tuple[OpResult | OpError, dict[str, str]]:
    """Screen an open-web result, then redact secrets from every result."""
    if isinstance(result, OpError):
        return result, {}
    screened: ScreenOutcome | None = None
    value = result.value
    if call.op.content_origin == ContentOrigin.OPEN_WEB:
        settings = screen_settings(call.services.config)
        screened = screen_result(value, settings)
        if screened.verdict == ContentScreenVerdict.QUARANTINED:
            refusal = OpError(
                "CONTENT_QUARANTINED",
                {
                    "finding_classes": list(screened.finding_classes),
                    "effect_applied": True,
                },
            )
            return refusal, screening_fields(screened, 0)
        value = screened.value
    value, redactions = redact_result(value, screen_settings(call.services.config))
    if screened is None and not redactions:
        return result, {}
    return replace(result, value=value), screening_fields(screened, redactions)


async def _output_hooks(
    call: _Call, result: OpResult | OpError
) -> tuple[OpResult | OpError, tuple[HookRecord, ...]]:
    chain = call.services.hooks
    if not call.hooks_enabled or not chain:
        return result, ()
    outcome = await chain.run_output(
        call.op.id, result, call.caller.tenant, call.caller.request_id, call.surface
    )
    return _hooked(result, outcome), outcome.records


def _hooked(result: OpResult | OpError, outcome: HookOutcome) -> OpResult | OpError:
    """What the caller reads after the hooks have seen the result."""
    if result.code in _LOST:
        # The hook has seen it, but nobody may read "nothing was done" in its place.
        return result
    if outcome.error is not None:
        applied = _APPLIED_DETAIL[not isinstance(result, OpError)]
        return OpError(outcome.error.code, {**outcome.error.details, **applied})
    if isinstance(result, OpError):
        return result
    return replace(result, value=outcome.subject)


#: The refusals of a plan that say nothing about the plan itself, only about this moment.
_FOR_NOW = frozenset({"UNAVAILABLE", "APPROVAL_REQUIRED"})


def _by_another_attempt(
    refused: OpResult | OpError, reservation: EffectReservation | None
) -> OpResult | OpError:
    """Of two attempts at one entry the other one used the plan, and may have sent."""
    if refused.code != "PLAN_CONSUMED" or reservation is None or not reservation.again:
        return refused
    return OpError("INDETERMINATE")


async def _not_begun(
    call: _Call,
    audit_ref: str,
    reservation: EffectReservation | None,
    refused: OpResult | OpError,
) -> OpResult | OpError:
    """The end of a call that was not sent, because its plan could not be used.

    A fault of a moment ends no approval. While the plan is unused, the entry is given
    back, and the same call can come again with the plan (ARBORA-OPS-R009.17). A plan that
    was used although no answer came back is not sent again: nobody can tell then which
    attempt used it.
    """
    refused = _by_another_attempt(refused, reservation)
    if refused.code not in _FOR_NOW:
        return await _record(call, audit_ref, reservation, refused)
    found = await _live_plan_refusal(call)
    if found is None or found.code == "UNAVAILABLE":
        await _give_back(call, reservation)
        return refused
    ended = OpError("INDETERMINATE") if found.code == "PLAN_CONSUMED" else found
    return await _record(call, audit_ref, reservation, ended)


async def _give_back(call: _Call, reservation: EffectReservation | None) -> None:
    """The audit entry stays reserved for the attempt that sends the call."""
    if reservation is None or call.services.effects is None:
        return
    try:
        await call.services.effects.release(reservation.reference)
    except Exception:
        # The entry stays taken: the next attempt is told that nobody knows its end.
        _logger.warning("the entry of %s stays taken", call.op.id, exc_info=True)


@contextmanager
def _attempt(effects: Any, reservation: EffectReservation | None) -> Iterator[None]:
    """One attempt at an entry; a stop in the middle leaves it to the next one."""
    try:
        yield
    finally:
        if reservation is not None and effects is not None:
            effects.let_go(reservation.reference)


async def _execute(
    call: _Call, audit_ref: str, reservation: EffectReservation | None
) -> OpResult | OpError:
    unscreened = _screen_params_refusal(call)
    if unscreened is not None:
        return await _record(call, audit_ref, reservation, *unscreened)
    effect = await call.effect(call.plan_ref)
    if effect is not None:
        return await _not_begun(call, audit_ref, reservation, effect)
    try:
        result = await _dispatch_outcome(call, audit_ref)
    except asyncio.CancelledError:
        indeterminate = OpError("INDETERMINATE", {"audit_ref": audit_ref})
        await _record(call, audit_ref, reservation, indeterminate)
        raise
    applied = _took_effect(call, result)
    result = gate_result(call.op.id, result)
    result = _require_source_block(call.op, result)
    result, evidence = _screen_outcome(call, result)
    result, hook_records = await _output_hooks(call, result)
    if hook_records:
        call = replace(call, hook_records=(*call.hook_records, *hook_records))
    return await _record(
        call, audit_ref, reservation, result, evidence, applied=applied
    )


def _require_source_block(op: Any, result: OpResult | OpError) -> OpResult | OpError:
    """A ``source_authority`` operation's result carries the engine's sources block."""
    from arbora.api.ops._common import require_sources_block
    from arbora.api.registry.spec import SOURCE_AUTHORITY

    if SOURCE_AUTHORITY not in op.tags or isinstance(result, OpError):
        return result
    try:
        require_sources_block(result.value)
    except OperationRefused as exc:
        return typed_refusal(exc)
    return result


def _static_refusal(op: Any, surface: Surface, params: Any) -> OpError | None:
    if not _effect_authority_valid(op.effect, op.confirm, op.principals):
        return OpError("UNAVAILABLE", {"reason": "invalid effect authority"})
    if surface not in op.surfaces:
        return OpError("SURFACE_NOT_ALLOWED")
    return about_every_tool(op.id, params)


async def _input_hooks(
    op: Any,
    arguments: Mapping[str, Any],
    caller: RequestCaller,
    surface: Surface,
    services: InvokeServices,
    enabled: bool,
) -> tuple[Mapping[str, Any], tuple[HookRecord, ...]] | OpError:
    """Run the input hooks; a redaction must still pass argument validation."""
    chain = services.hooks
    if not enabled or not chain:
        return arguments, ()
    outcome = await chain.run_input(
        op.id, claim_values(arguments), caller.tenant, caller.request_id, surface
    )
    if outcome.error is not None:
        return outcome.error
    if outcome.subject == claim_values(arguments):
        return arguments, outcome.records
    revalidated = _arguments(op, outcome.subject, services)
    if isinstance(revalidated, OpError):
        return revalidated
    return revalidated, outcome.records


_Resolved = tuple[Any, RequestCaller, FleetCallDecision | None]


async def _derived(
    resolved: _Resolved,
    services: InvokeServices,
    derive: Callable[[Any], Awaitable[Any]],
    what: str,
) -> Any:
    """What arbora reads as the caller before a plan is made, or the refusal."""
    op, caller, decision = resolved
    try:
        async with execution_context(
            op, caller, services.runtime, None, decision, services.registry.digest
        ) as context:
            return await derive(replace(context, operation_services=services))
    except (OperationRefused, EngineRefusal, FleetRefusal) as refused:
        return typed_refusal(refused)
    except Exception:
        _logger.warning("%s of %s is unknown", what, op.id, exc_info=True)
        return OpError("UNAVAILABLE", {"reason": f"{what} is not known"})


async def _settled_arguments(
    op: Any,
    given: Mapping[str, Any],
    resolved: _Resolved,
    surface: Surface,
    services: InvokeServices,
    enabled: bool,
) -> tuple[Mapping[str, Any], tuple[HookRecord, ...]] | OpError:
    """The arguments after the input hooks, with what arbora reads for the caller."""
    from arbora.api.ops.completed_arguments import COMPLETED

    hooked = await _input_hooks(op, given, resolved[1], surface, services, enabled)
    complete = COMPLETED.get(op.id)
    if complete is None or isinstance(hooked, OpError):
        return hooked
    arguments, records = hooked
    found = await _derived(
        resolved,
        services,
        lambda context: complete(context, claim_values(arguments)),
        "an argument",
    )
    if not isinstance(found, OpError):
        found = _arguments(op, found, services)
    return found if isinstance(found, OpError) else (found, records)


async def _prepared(
    op_id: str,
    params: Mapping[str, Any],
    caller: RequestCaller | None,
    surface: Surface,
    services: InvokeServices,
    nested: NestedCall | None = None,
    **options: Any,
) -> _Call | OpError:
    """Validate, authorize and admit one request; nothing is confirmed or run yet."""
    op = services.registry.get(op_id)
    if op is None:
        return OpError("UNKNOWN_OP")
    refused = _static_refusal(op, surface, params)
    if refused is not None:
        return refused
    params, envelope = split_envelope(op, params)
    caller = with_own_client(
        op.id,
        params,
        caller,
        nested=nested is not None,
        clients=person_clients(services.config),
    )
    arguments = await _asked_arguments(
        op, params, caller, services, options.get("plan_ref")
    )
    if isinstance(arguments, OpError):
        return arguments
    resolved = await _resolve(op, arguments, caller, services)
    if isinstance(resolved, OpError):
        return resolved
    effective_op, verified, decision = resolved
    bound_arguments = bind_agent_ref(effective_op, arguments, verified)
    if isinstance(bound_arguments, OpError):
        return bound_arguments
    enabled = options.get("hooks_enabled", True)
    settled = await _settled_arguments(
        op, bound_arguments, resolved, surface, services, enabled
    )
    if isinstance(settled, OpError):
        return settled
    arguments, input_records = settled
    call = _Call(
        effective_op,
        arguments,
        verified,
        surface,
        services,
        decision,
        hook_records=input_records,
        envelope=envelope,
        nested=nested is not None,
        covered_by=_covering(nested, effective_op, arguments),
        **options,
    )
    admitted = await _admission_gate(call)
    if isinstance(admitted, OpError):
        return admitted
    return replace(call, admission_evidence=admitted)


def _covering(
    nested: NestedCall | None, op: Any, arguments: Mapping[str, Any]
) -> ApprovedInner | None:
    """The outer plan, when it covers exactly this call; else the call stands alone."""
    approved = nested.approved if nested is not None else None
    if approved is None or not approved.covers(op, arguments):
        return None
    return approved


async def _declared_inner(call: _Call) -> InnerCall | OpError | None:
    """The call that this operation makes by its own definition."""
    from arbora.api.ops.inner_calls import INNER_CALLS, inner_call_of

    if call.op.id not in INNER_CALLS:
        return None
    found: InnerCall | OpError | None = await _derived(
        (call.op, call.caller, call.decision),
        call.services,
        lambda context: inner_call_of(context, call.op.id, call.arguments),
        "the inner call",
    )
    return found


async def _with_inner(call: _Call) -> _Call | OpError:
    """Check the inner call of a gated operation before its plan is issued or used up.

    An inner call that would be refused refuses here, so no approval is used up for
    nothing (ARBORA-OPS-R918.20).
    """
    if not call.plans_itself:
        return call
    found = await _declared_inner(call)
    if found is None or isinstance(found, OpError):
        return found or call
    checked = await _prepared(
        found.op_id,
        claim_values(found.arguments),
        call.caller,
        Surface.HTTP,
        call.services,
        NestedCall(),
        plan_ref=None,
        idempotency_key=nested_key(call.plan_ref or "plan", found.op_id, None),
        resolved_from_intent=False,
    )
    if isinstance(checked, _Call) and found.covered:
        inner = InnerPlan.of(checked.op, checked.action_class, checked.arguments)
        call = replace(call, inner=inner)
        checked = replace(checked, covered_by=ApprovedInner("", None, "", inner))
    refused = checked if isinstance(checked, OpError) else await _own_gate(checked)
    if refused is None:
        return call
    return OpError(refused.code, {**refused.details, "inner_op": found.op_id})


async def _own_gate(call: _Call) -> OpError | None:
    """Why the inner call would not run now; it never gets a plan of its own here."""
    if call.plans_itself:
        reason = "the inner call needs an approval of its own"
        return OpError("CONFIRMATION_REQUIRED", {"reason": reason})
    refused = await _confirmation_gate(call)
    return refused if isinstance(refused, OpError) else None


@names_the_fix
@observed
async def invoke(
    op_id: str,
    params: Mapping[str, Any],
    caller: RequestCaller | None,
    surface: Surface,
    *,
    services: InvokeServices,
    plan_ref: str | None = None,
    idempotency_key: str | None = None,
    resolved_from_intent: bool = False,
    hooks_enabled: bool = True,
    require_plan: bool = False,
    nested: NestedCall | None = None,
) -> OpResult | OpError:
    """One fail-closed validation, authorization, effect and outcome boundary."""
    prepared = await _prepared(
        op_id,
        params,
        caller,
        surface,
        services,
        nested,
        plan_ref=plan_ref,
        idempotency_key=idempotency_key,
        resolved_from_intent=resolved_from_intent,
        hooks_enabled=hooks_enabled,
        require_plan=require_plan,
    )
    if isinstance(prepared, OpError):
        return prepared
    if idempotency_key is None and plan_ref is None:
        key = derived_fleet_key(prepared.op, prepared.arguments, prepared.caller)
        prepared = replace(prepared, idempotency_key=key)
    call = await _with_inner(prepared)
    if isinstance(call, OpError):
        return call
    call = await with_run_rule(await as_approved(call), _is_held)
    early = await _confirmation_gate(call)
    if early is not None:
        return early
    bound = await _bind_caller(call)
    if isinstance(bound, OpError):
        return bound
    call = replace(call, caller=bound)
    reserved = await _reserve(call)
    if not isinstance(reserved, tuple):
        return reserved
    with (
        connector_mark(asked=call.op.id == CALLED_TOOL_OPERATION),
        _attempt(services.effects, reserved[1]),
    ):
        answer = await _execute(call, *reserved)
    await services.answered_calls.note(call, answer)
    return answer
