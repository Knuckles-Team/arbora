"""Which calls arbora leaves to the judgement of their connector (ARBORA-OPS-R867.6)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from arbora.api.invoke.call_keys import derived_fleet_key
from arbora.api.invoke.pipeline_services import FleetCallDecision
from arbora.api.registry import Confirm, Effect

__all__ = ["as_unapproved"]


def _wants_a_plan(call: Any) -> bool:
    named = call.plan_ref is not None or call.require_plan
    return named or call.resolved_from_intent or not call.plans_itself


def _left_to_the_connector(decision: FleetCallDecision | None) -> bool:
    return decision is not None and decision.effect_by_call and not decision.pays


def as_unapproved(call: Any) -> Any | None:
    """The same call as a plain write, when its connector may judge it.

    A caller that asks for a plan, brings one or named only an intent gets the plan.
    """
    if _wants_a_plan(call) or not _left_to_the_connector(call.decision):
        return None
    write = call.op.model_copy(update={"effect": Effect.WRITE, "confirm": Confirm.NONE})
    return replace(
        call,
        op=write,
        idempotency_key=call.idempotency_key
        or derived_fleet_key(write, call.arguments, call.caller),
        admission_evidence={**call.admission_evidence, "approval": "absent"},
    )
