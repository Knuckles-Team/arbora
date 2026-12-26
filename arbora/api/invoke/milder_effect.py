"""An approval for a stricter effect also covers a milder one (ARBORA-OPS-R918.54).

A connector may state another effect between the question and the answer, because its new
pack is in or because it answers each person anew. What a person approved as destructive
may then run as a write. A stricter effect than the approved one needs a new question.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from dataclasses import fields, replace
from types import MappingProxyType
from typing import Any

from arbora.api.invoke.pipeline_services import FleetCallDecision
from arbora.api.invoke.run_requests import by_run_rule, grant_of
from arbora.api.registry import Confirm, Effect
from arbora.security.operation_result import OpError

__all__ = ["as_approved", "changed_meanwhile", "covers"]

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
#: What the proof of a release settles. Until it is there no secret argument can be read,
#: which hides more than the declaration does, and nothing is called an identifier.
#: Nothing else may differ.
_OF_THE_PROOF = ("release", "secret_arguments", "plain_arguments")

_logger = logging.getLogger(__name__)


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


def _proven_meanwhile(
    admitted: FleetCallDecision, now: FleetCallDecision
) -> FleetCallDecision:
    """``now`` as admitted, when the proof of its release is all that came in between.

    The connector, its address, the tool, the release and the effect are the same. The
    release is a part of ``definition``.
    """
    proven = (bool(admitted.release), bool(now.release)) == (True, False)
    if not proven or admitted.secret_arguments is not None:
        return now
    return replace(now, **{name: getattr(admitted, name) for name in _OF_THE_PROOF})


def _moved(admitted: FleetCallDecision, now: FleetCallDecision | None) -> list[str]:
    """The names of the facts that differ, never a value."""
    names = (field.name for field in fields(FleetCallDecision))
    return [n for n in names if getattr(admitted, n) != getattr(now, n, None)]


def changed_meanwhile(
    admitted: FleetCallDecision, now: FleetCallDecision | None
) -> OpError | None:
    """Why a call is not dispatched as it was admitted; ``None`` when it may go on.

    It names what changed: a refusal that says nothing helps nobody (ARBORA-OPS-R867.1).
    """
    if now == admitted:
        return None
    moved, goes_on = _moved(admitted, now), covers(admitted, now)
    _logger.warning("judged again: changed=%s goes_on=%s", ",".join(moved), goes_on)
    if goes_on:
        return None
    said = ", ".join(name.replace("_", " ") for name in moved)
    return OpError(
        "UNAVAILABLE",
        {
            "reason": "changed_while_it_was_checked",
            "next_step": f"Nothing was sent. The tool changed meanwhile: {said}. "
            "Send the call again with a new key.",
        },
    )


def covers(admitted: FleetCallDecision, now: FleetCallDecision | None) -> bool:
    """Whether ``now`` is what was admitted, or the same call with a milder effect."""
    return now is not None and _covers(admitted, _proven_meanwhile(admitted, now))


def _covers(admitted: FleetCallDecision, now: FleetCallDecision) -> bool:
    if not _is_stricter(admitted.effect.value, now.effect.value):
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
