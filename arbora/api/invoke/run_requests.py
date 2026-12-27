"""What an agent run may do by itself, and what its person decides (ARBORA-OPS-R867.14).

The engine asks for a confirmation while it has no experience with a kind of action. For a
person that is a preview and a second call. A run that sends its own plan back would only
confirm itself, so its plan files an approval item and the person decides: once, for exactly
this call. What a run may do without a question stands in the registry (``free_in_run``),
and it changes nothing of the person's and nothing outside.

An engine that allows the action, a standing authorization and the bypass of a person who
switched it on stay as they are.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import replace
from types import MappingProxyType
from typing import Any, cast

from arbora.api.invoke.action_class import joint_of
from arbora.api.invoke.autonomy import is_uncalibrated
from arbora.api.invoke.gate_class import ASKING_SOURCES
from arbora.api.invoke.plan import is_answered_by
from arbora.api.invoke.plan_refusals import approval_id_for
from arbora.api.registry import Effect, FreeInRun
from arbora.api.registry.spec import BRAKES
from arbora.run_origin import acts_in_run, in_agent_run
from arbora.security.operation_result import OpError
from arbora.security.run_carried import carried

__all__ = [
    "ASKS_A_PERSON",
    "RUN_WAITS",
    "answers_own_run",
    "asking_a_person",
    "by_run_rule",
    "grant_of",
    "run_clears",
    "waiting_words",
    "with_run_rule",
]

logger = logging.getLogger(__name__)

#: What a held call tells the model, so that it does not try its way round the question.
#: In the details of a plan: an approval question belongs to it.
ASKS_A_PERSON = "asks_a_person"
RUN_WAITS = (
    "A person decides about this call; the question is in front of them. Do not repeat "
    "the call and do not change it to get round the question. Go on with other work, or "
    "say what waits and end. After the approval send the call with this plan_ref; the "
    "plan has the arguments, so leave them out."
)

_FREE: Mapping[FreeInRun, Callable[[Mapping[str, Any]], bool]] = MappingProxyType(
    {
        FreeInRun.ALWAYS: lambda _: True,
        FreeInRun.RUN_SCOPE: lambda arguments: arguments.get("scope") == "run",
        # Without a confirmed list of writes the program only reads: each call is judged
        # by the registry's class of its tool, and a write is recorded, not carried out.
        FreeInRun.READS_ONLY: lambda arguments: not arguments.get("approved_writes"),
    }
)


def _acts_by_itself(op: Any) -> bool:
    """In a run, and everywhere for a brake: ending a mode waits for nothing."""
    return in_agent_run() or op.id in BRAKES


def _is_free(op: Any, arguments: Mapping[str, Any]) -> bool:
    kind = op.free_in_run
    return kind is not None and _acts_by_itself(op) and _FREE[kind](arguments)


def run_clears(call: Any, refusal: OpError | None) -> OpError | None:
    """Lift the cold engine's hold for what a run may do by itself, and only that hold."""
    if not is_uncalibrated(refusal) or not _is_free(call.op, call.arguments):
        return refusal
    cast(dict, call.admission_evidence)["free_in_run"] = call.op.free_in_run.value
    return None


def waiting_words(asks: bool, plan_ref: str) -> dict[str, Any]:
    """Whether a person has to decide first; a run is told more, with the question's id."""
    if not asks:
        return {}
    if not in_agent_run():
        return {ASKS_A_PERSON: True}
    return {
        ASKS_A_PERSON: True,
        "next": RUN_WAITS,
        "approval_id": approval_id_for(plan_ref),
    }


def asking_a_person(op: Any) -> Any:
    """``op`` under the built-in rule, when a run asks for it."""
    if not in_agent_run():
        return op
    return op.model_copy(update={"built_in_rule": True})


async def with_run_rule(call: Any, held: Callable[[Any], Awaitable[bool]]) -> Any:
    """``call`` with the rule that an ordinary write of a run has.

    ``held`` says whether the engine still wants a confirmation. A plan keeps the rule it
    was made under, also when somebody else sends it back.
    """
    if call.op.effect is not Effect.WRITE or not call.plans_itself:
        return call
    if call.plan_ref is not None:
        return await _as_planned(call)
    if acts_in_run(call.caller.session) and await _is_held(call, held):
        return replace(call, op=asking_a_person(call.op))
    return call


def _needs_the_starter(call: Any) -> bool:
    """Whether a run asks for a change that needs a right which no run carries."""
    needed = frozenset(call.op.scopes)
    in_delegation = bool(getattr(call.caller.session, "run_delegation", ""))
    return in_delegation and carried(needed) != needed


async def _is_held(call: Any, held: Callable[[Any], Awaitable[bool]]) -> bool:
    known = (
        call.op.only_a_person,
        bool(call.arguments.get("approved_writes")),
        # Only the yes of a person carries it out (ARBORA-A2A-R001.2.2.6).
        _needs_the_starter(call),
    )
    return any(known) or await held(call)


async def _as_planned(call: Any) -> Any:
    grant = await grant_of(call)
    asks = grant.get("gate_source") in ASKING_SOURCES
    if by_run_rule(str(grant.get("gate_subject") or "")):
        rule = call.op.model_copy(update={"built_in_rule": True})
        call = replace(call, op=rule)
    # What a run sends back confirms nothing by itself; the decision of a person does.
    return replace(call, plan_counts=asks or not acts_in_run(call.caller.session))


async def answers_own_run(call: Any) -> bool:
    """Whether this is the person who asked, with a plan that their word is enough for.

    It is an ordinary write of their run, or the removal of a thing of their own.

    The plan store judges the answer; here it only does not wait for another person.
    """
    if call.plan_ref is None or not call.caller.in_person:
        return False
    grant = await grant_of(call)
    own = grant.get("principal") == call.caller.principal
    factor = getattr(call.caller, "mfa_at_ms", None)
    return own and is_answered_by(grant, second_factor_at_ms=factor)


async def grant_of(call: Any) -> Mapping[str, Any]:
    """What the plan of ``call`` was made for; empty when it can not be read."""
    read = getattr(call.services.plans, "grant_of", None)
    if read is None:
        return {}
    try:
        return cast("Mapping[str, Any]", await read(call.plan_ref, call.caller.tenant))
    except Exception:
        logger.warning("the plan can not be read; it confirms nothing", exc_info=True)
        return {}


def by_run_rule(subject: str) -> bool:
    """Whether the plan was gated by a built-in rule."""
    joint = joint_of(subject)
    return joint is not None and (joint.asked or not joint.outer)
