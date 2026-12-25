"""An approval for a stricter effect also covers a milder one (ARBORA-OPS-R918.54).

A connector may state another effect between the question and the answer, because its new
pack is in or because it answers each person anew. What a person approved as destructive
may then run as a write. A stricter effect than the approved one needs a new question.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import Any

from arbora.api.invoke.pipeline_services import FleetCallDecision
from arbora.api.invoke.run_requests import by_run_rule, grant_of
from arbora.api.registry import Confirm, Effect

__all__ = ["as_approved", "covers"]

_CONFIRMS: Mapping[str, Confirm] = MappingProxyType(
    {
        Effect.READ.value: Confirm.NONE,
        Effect.WRITE.value: Confirm.NONE,
        Effect.DESTRUCTIVE.value: Confirm.PLAN,
        Effect.ADMIN.value: Confirm.CONSOLE,
    }
)
_ORDER = tuple(_CONFIRMS)
#: What makes a call stricter beside its effect. An approval that had it covers a call
#: that no longer has it, and never the other way round.
_STRICTER = ("only_a_person", "pays")


def _still(op: Any, grant: Mapping[str, Any], name: str) -> bool:
    return getattr(op, name) or grant.get(name) == "yes"


def _is_stricter(one: str, other: str) -> bool:
    return one in _ORDER and _ORDER.index(one) > _ORDER.index(other)


async def as_approved(call: Any) -> Any:
    """``call`` under the effect of its plan, when the tool states a milder one now.

    Nothing is approved here. The plan store still compares every field of the plan, and
    the gate of the approved effect is asked again.
    """
    if call.decision is None or call.plan_ref is None:
        return call
    grant = await grant_of(call)
    effect = str(grant.get("effect") or "")
    if not _is_stricter(effect, call.op.effect.value):
        return call
    judged = {
        "effect": Effect(effect),
        "confirm": _CONFIRMS[effect],
        "built_in_rule": by_run_rule(str(grant.get("gate_subject") or "")),
        **{name: _still(call.op, grant, name) for name in _STRICTER},
    }
    return replace(
        call,
        op=call.op.model_copy(update=judged),
        decision=replace(call.decision, **judged),
    )


def covers(admitted: FleetCallDecision, now: FleetCallDecision | None) -> bool:
    """Whether ``now`` is what was admitted, or the same call with a milder effect."""
    if now is None or not _is_stricter(admitted.effect.value, now.effect.value):
        return now == admitted
    if any(getattr(now, name) > getattr(admitted, name) for name in _STRICTER):
        return False
    return admitted == replace(
        now,
        effect=admitted.effect,
        confirm=admitted.confirm,
        built_in_rule=admitted.built_in_rule,
        only_a_person=admitted.only_a_person,
        pays=admitted.pays,
    )
