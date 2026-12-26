"""What becomes of each request at the door: one event, and a record of a refused act.

An event says ``admitted`` only when the call was reserved or ran (ARBORA-OPS-R960.3).
A changing act that arbora refuses leaves an entry in the audit too, with the status
``denied`` (ARBORA-OPS-R036.5); the answer to the caller stays the same.
"""

from __future__ import annotations

import functools
import logging
from collections.abc import Mapping
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from arbora.api.invoke.audit_evidence import REFUSED
from arbora.api.invoke.steps import RequestCaller, authenticate
from arbora.api.registry import AuditClass, Effect, Surface
from arbora.core.call_facts import call_facts
from arbora.observability.state import SideRecord
from arbora.security.audit_event import audit_event
from arbora.security.operation_result import OpError, OpResult

if TYPE_CHECKING:
    from arbora.api.invoke.pipeline_services import InvokeServices

__all__ = ["emit_plan_rejection", "mark_admitted", "observed"]

_THROTTLED = frozenset({"RATE_LIMITED", "CAPACITY_THROTTLED", "LOAD_CAP_EXCEEDED"})
_SECURITY_REFUSALS = frozenset({"SCOPE_REQUIRED", "SUBJECT_ACCESS_DENIED"})
#: Answers that are no decision about an act: the request names none.
_NO_ACT = frozenset({"INVALID_ARGUMENT", "UNKNOWN_OP"})
#: Invocations decided and still running: the admission queue the events report.
_in_flight = 0
_OBSERVER_READ = "observer.events.list"

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class _Admission:
    """Whether the request that runs in this context came through the door."""

    admitted: bool = False


_ADMISSION: ContextVar[_Admission | None] = ContextVar("arbora_admission", default=None)


def mark_admitted() -> None:
    """Say that the running request is reserved, or needs no reservation, and goes on."""
    running = _ADMISSION.get()
    if running is not None:
        running.admitted = True


def _waits(outcome: OpResult | OpError) -> bool:
    """Whether the call has a plan that waits for a person; nobody refused it."""
    planned = outcome.code == "CONFIRMATION_REQUIRED" and "plan_ref" in outcome.details
    return planned or outcome.code == "APPROVAL_REQUIRED"


def _state(outcome: OpResult | OpError, admitted: bool) -> str:
    if outcome.code in _THROTTLED:
        return "rate_limited"
    if not admitted and _waits(outcome):
        return "held"
    return "admitted" if admitted or isinstance(outcome, OpResult) else "refused"


def _emit_admission(
    op_id: str, verb: str, caller: RequestCaller | None, code: str, state: str
) -> None:
    """One ``admission`` event for the decision, and a ``security_audit`` deny for a scope refusal."""
    from arbora.observer.emit import ObserverKind, emit

    tenant = str(caller.tenant) if caller is not None else None
    subject = f"urn:arbora:op:{op_id}"
    emit(
        ObserverKind.ADMISSION,
        subject,
        state,
        code if state != "admitted" else "",
        {"op": op_id, "verb": verb, "queue_depth": str(_in_flight)},
        tenant=tenant,
    )
    if code in _SECURITY_REFUSALS:
        emit(
            ObserverKind.SECURITY_AUDIT,
            subject,
            "deny",
            code,
            {"action": "admission"},
            tenant=tenant,
        )


def emit_plan_rejection(
    op_id: str, params: Mapping[str, Any], outcome: OpResult | OpError
) -> None:
    """An expired plan of ``ops.process.terminate`` rejects the remediation proposal."""
    if (
        op_id != "ops.process.terminate"
        or not isinstance(outcome, OpError)
        or outcome.code != "PLAN_EXPIRED"
        or not isinstance(params.get("run_id"), str)
    ):
        return
    from arbora.api.domain.agent_host.port_services import run_iri
    from arbora.observer.machines import RemediationEvent, RemediationMachine

    RemediationMachine(run_iri(params["run_id"])).apply(RemediationEvent.REJECT)


def _is_act(op: Any) -> bool:
    """Whether the operation can change something, and its calls are audited."""
    changes = op.effect is not Effect.READ or op.id == "fleet.call"
    return changes and op.audit is not AuditClass.NONE


async def _record_refusal(
    op: Any,
    params: Mapping[str, Any],
    caller: RequestCaller,
    surface: Surface,
    code: str,
    services: InvokeServices,
) -> None:
    """Write the entry of an act that a known caller asked for and arbora refused.

    The entry has a request id of its own, because the call that asked may be a part of a
    request with an entry already. A failure changes no answer; health counts it.
    """
    who = replace(caller, request_id=f"refused-{uuid4().hex}")
    said = {"refusal": code}
    try:
        event = audit_event(op, params, who, surface, REFUSED, evidence=said)
        event["audit_ref"] = await services.audit_preflight(event, op.audit, who)
        await services.audit_write(event, op.audit, who)
        services.side_records.kept(SideRecord.REFUSED_ACT)
    except Exception:
        services.side_records.lost(SideRecord.REFUSED_ACT)
        logger.warning("the refusal of %s is not recorded", op.id, exc_info=True)


async def _settle(
    op_id: str,
    params: Mapping[str, Any],
    caller: RequestCaller | None,
    surface: Surface,
    services: InvokeServices,
    outcome: OpResult | OpError,
    admitted: bool,
) -> None:
    """Report one decided request; reading the event log writes no event."""
    op = services.registry.get(op_id)
    code = outcome.code if isinstance(outcome, OpError) else ""
    state = _state(outcome, admitted)
    if op_id != _OBSERVER_READ:
        _emit_admission(op_id, op.verb.value if op else "", caller, code, state)
    emit_plan_rejection(op_id, params, outcome)
    if state != "refused" or code in _NO_ACT or op is None or not _is_act(op):
        return
    if caller is not None and authenticate(caller) is None:
        await _record_refusal(op, params, caller, surface, code, services)


def observed(inner: Any) -> Any:
    """Report what became of each request at the door (ARBORA-OPS-R960.3, R036.5)."""

    @functools.wraps(inner)
    async def invoke(
        op_id: str,
        params: Mapping[str, Any],
        caller: RequestCaller | None,
        surface: Surface,
        *,
        services: InvokeServices,
        **options: Any,
    ) -> OpResult | OpError:
        global _in_flight
        _in_flight += 1
        admission = _Admission()
        token = _ADMISSION.set(admission)
        try:
            with call_facts(op_id):
                outcome: OpResult | OpError = await inner(
                    op_id, params, caller, surface, services=services, **options
                )
        finally:
            _ADMISSION.reset(token)
            _in_flight -= 1
        facts = (op_id, params, caller, surface, services)
        await _settle(*facts, outcome, admission.admitted)
        return outcome

    return invoke
