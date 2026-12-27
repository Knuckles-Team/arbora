"""An operator's rule for an operation that would otherwise run without a question.

A plan is gated by the rule when it is made and when it is used. A call without a plan runs
because the engine knows such actions, a grant covers it, a run may do it by itself or a
person asked for it themselves. None of these lifts a rule that an operator wrote for
exactly this operation (ARBORA-OPS-R918.2): the call is refused, and its preview asks the
person whom the rule names.

An engine method that carries others is no way around such a rule: the held method has to be
called itself (:func:`carried_under_rule`).
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from arbora.api.invoke.autonomy import (
    CAUSE_STORED_RULE,
    HINT_PREVIEW,
    REASON_CONFIRMATION,
)
from arbora.api.invoke.gate_class import DefaultsMissing, GateUnreadable, current_gate
from arbora.api.invoke.personal_acts import carried_operations, direct_call_required
from arbora.api.registry import Effect
from arbora.security.operation_result import OpError

__all__ = ["carried_under_rule", "held_by_rule"]

#: A stop never waits for somebody, and a decision about an approval has its own check:
#: under a rule nobody could approve any more, the rule's own approvals included.
_NEVER_WAITS = frozenset(
    {"agents.autonomy.stop", "agents.tasks.cancel", "approvals.decide"}
)


async def held_by_rule(call: Any, refusal: OpError | None) -> OpError | None:
    """``refusal``, else the one of an operator's rule for a write that no plan covers."""
    planned = call.plan_ref is not None or call.covered_by is not None
    if refusal is not None or planned:
        return refusal
    return await _rule_refusal(call, call.op, call.action_class, _asks_first())


async def carried_under_rule(call: Any, refusal: OpError | None) -> OpError | None:
    """``refusal``, else the one of a rule for a method that ``call`` carries inside.

    A plan or a grant for the carrier says nothing about the method, so it lifts nothing.
    """
    if refusal is not None:
        return refusal
    inside = carried_operations(call.op.id, call.arguments, call.services.registry)
    if "" in inside:
        return OpError("UNAVAILABLE", {"reason": "carried method unreadable"})
    served = {method: op for method, op in inside.items() if op is not None}
    return await _first_held(call, served)


async def _first_held(call: Any, inside: Mapping[str, Any]) -> OpError | None:
    for method, op in inside.items():
        refused = await _rule_refusal(call, op, op.id, direct_call_required(method))
        if refused is not None:
            return refused
    return None


async def _rule_refusal(
    call: Any, op: Any, action_class: str, under_rule: OpError
) -> OpError | None:
    """``under_rule`` when an operator's rule holds ``op``; an unreadable rule refuses."""
    if not _may_be_held(op):
        return None
    try:
        gate = await current_gate(
            call.services.gate_reader, action_class, call.caller.tenant
        )
    except DefaultsMissing:
        return None  # no operator's rule; the default ones are for what plans anyway
    except GateUnreadable:
        logging.getLogger(__name__).warning(
            "the approval rule of %s is unreadable", op.id, exc_info=True
        )
        return OpError("UNAVAILABLE", {"reason": "approval rule unavailable"})
    return under_rule if gate.source == "engine" else None


def _may_be_held(op: Any) -> bool:
    return op.effect != Effect.READ and op.id not in _NEVER_WAITS


def _asks_first() -> OpError:
    details = {
        "reason": REASON_CONFIRMATION,
        "hint": HINT_PREVIEW,
        "cause": CAUSE_STORED_RULE,
    }
    return OpError("CONFIRMATION_REQUIRED", details)
