"""The agent of a step waits for the decision of its person (ARBORA-A2A-R043.1).

A run that a person started alone ends with its open question, and the person starts the
next one. The step of a graph can not do that: other steps need its result. So the call
waits, and with the approval arbora sends exactly the approved plan, once. The wait counts
neither for the step nor for the run around it, and the end of the question ends it.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping
from types import MappingProxyType
from typing import Any

from arbora.agent_runs import require_run_effect
from arbora.api.invoke.asked_questions import QuestionState, plan_ref_of
from arbora.core.call_ending import CallEnding, ending_of
from arbora.core.tool_work import only_waits
from arbora.fleet.gated_model import current_run
from arbora.security.proposer import proposer_of

__all__ = ["after_decision"]

#: After how many seconds the engine is asked for the decision again. A person who looks at
#: the question answers soon. One who is away finds a run that asks seldom: many agents of
#: many graphs can wait at once, and each look costs several reads.
_FIRST_LOOK_S, _LOOKS_LATER, _LAST_LOOK_S = 1.0, 1.5, 15.0

#: What the model reads when its call was not approved, by how the question ended.
_NOT_APPROVED: Mapping[QuestionState, tuple[str, str]] = MappingProxyType(
    {
        QuestionState.DENIED: (
            "APPROVAL_DENIED",
            "The person said no, so nothing was done. Do not ask again in another way.",
        ),
        QuestionState.EXPIRED: (
            "APPROVAL_EXPIRED",
            "Nobody decided in time, so nothing was done. Say that it was not done.",
        ),
    }
)

Call = Callable[[Mapping[str, Any]], Awaitable[Any]]


def _waiting_step() -> Any:
    """The run that works here when it is the step of a graph, else ``None``."""
    run = current_run()
    definition = getattr(run, "definition", None)
    return run if getattr(definition, "is_step", False) else None


async def _decided(run: Any, approval_id: str) -> QuestionState | None:
    """How the question ended; ``None`` when it is none of this run."""
    principal, _kind = proposer_of(run.session)
    look_s = _FIRST_LOOK_S
    while True:
        state = await run.history.questions.state(
            run.session.tenant, principal, run.work_item_id, approval_id
        )
        if state is not QuestionState.OPEN:
            return state
        async with only_waits(for_a_person=True):
            await asyncio.sleep(look_s)
        look_s = min(look_s * _LOOKS_LATER, _LAST_LOOK_S)
        # A stop, or a right that the person lost, ends the wait like any other work.
        await require_run_effect()


def _refused(state: QuestionState | None, approval_id: str, payload: Any) -> Any:
    """What the model reads for a question without an approval; else the held answer."""
    if state is None or state not in _NOT_APPROVED:
        return payload
    code, text = _NOT_APPROVED[state]
    details = {"approval_id": approval_id, "next_step": text}
    error = {"code": code, "source": "arbora", "message": text, "details": details}
    return {"ok": False, "error": {**error, "retryable": False}}


async def after_decision(call: Call, asked: Mapping[str, Any], payload: Any) -> Any:
    """``payload``, or what became of the held call once its person decided.

    Only the first answer of a call waits. The approved plan is sent once, and its answer
    counts whatever it is.
    """
    ending, approval_id = ending_of(payload)
    run = _waiting_step()
    if run is None or approval_id is None or ending is not CallEnding.ASKED:
        return payload
    if asked.get("plan_ref"):
        return payload
    state = await _decided(run, approval_id)
    if state is not QuestionState.APPROVED:
        return _refused(state, approval_id, payload)
    plan = {"plan_ref": plan_ref_of(approval_id), "execute": True}
    kept = {key: asked[key] for key in ("op", "idempotency_key") if asked.get(key)}
    return await call({**kept, **plan})
