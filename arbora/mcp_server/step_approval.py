"""A call of a run waits for its person (ARBORA-PTE-R005, ARBORA-A2A-R043.1).

The call waits in its place, and with the approval arbora sends exactly the approved plan,
once. The wait counts neither for the call nor for the run around it. After the set time a
first run is put aside: its places are free, and it goes on from its checkpoint after the
decision. The step of a graph waits to the end of its question, as other steps need it.
A run in a coding session waits too: its person is there and reads the question in place
(ARBORA-ACP-R001.11.11).
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from types import MappingProxyType
from typing import Any

from arbora.agent_runs import client_of_run, require_run_effect
from arbora.api.invoke.asked_questions import QuestionState, plan_ref_of
from arbora.core.call_ending import CallEnding, ending_of
from arbora.core.run_end import RunEnd, RunEnded
from arbora.core.tool_work import only_waits
from arbora.fleet.gated_model import current_run
from arbora.security.proposer import proposer_of

__all__ = [
    "after_decision",
    "approved_plan",
    "keep_a_no",
    "not_approved",
    "put_aside",
    "refused_before",
]

logger = logging.getLogger(__name__)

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
            "Nobody answered in time, so nothing was done. Say that it was not done.",
        ),
        QuestionState.UNUSED: (
            "APPROVAL_EXPIRED",
            "The person said yes, but the approval ended before the call was sent. "
            "Nothing was done. Say that it was not done.",
        ),
    }
)

Call = Callable[[Mapping[str, Any]], Awaitable[Any]]


def _can_wait(run: Any) -> bool:
    """Whether a person is asked in place: a run with a record, a step, or a session."""
    is_step = getattr(getattr(run, "definition", None), "is_step", False)
    noted = getattr(run, "waits", None) is not None
    return any((noted, is_step, client_of_run(run) is not None))


def _waiting_run() -> Any:
    """The run that works here when its calls wait for a person, else ``None``."""
    run = current_run()
    return run if _can_wait(run) else None


async def _show(client: Any, approval_id: str, asked: Mapping[str, Any]) -> None:
    """Show the question; without it the person still finds it on the approvals page."""
    try:
        await client.show_question(approval_id, asked)
    except Exception:
        logger.warning("a question was not shown in its session", exc_info=True)


@asynccontextmanager
async def _shown(
    run: Any, approval_id: str, asked: Mapping[str, Any]
) -> AsyncIterator[None]:
    """The question stands in the person's session until it is decided, wherever that is."""
    client = client_of_run(run)
    if client is None:
        yield
        return
    showing = asyncio.create_task(_show(client, approval_id, asked))
    try:
        yield
    finally:
        showing.cancel()
        await asyncio.gather(showing, return_exceptions=True)


def put_aside(run: Any, approval_id: str) -> Exception:
    """The end of the work of ``run`` until its question is decided."""
    from meristem.host_ports import CallParked

    from arbora.a2a.run_waits import RunPutAside

    run.end(RunPutAside(approval_id))
    return CallParked(approval_id)


def _left(run: Any, approval_id: str, until: float) -> float:
    """The seconds that the call may still wait in its place, or the run is put aside."""
    left_s = until - time.monotonic()
    if left_s <= 0:
        raise put_aside(run, approval_id)
    return left_s


async def _decided(
    run: Any, approval_id: str, wait_s: float = math.inf
) -> QuestionState | None:
    """How the question ended; ``None`` when it is none of this run.

    Raises:
        CallParked: it was still open after ``wait_s``, so the run is put aside.
    """
    principal, _kind = proposer_of(run.session)
    look_s, until = _FIRST_LOOK_S, time.monotonic() + wait_s
    while True:
        state = await run.history.questions.state(
            run.session.tenant, principal, run.work_item_id, approval_id
        )
        if state is not QuestionState.OPEN:
            return state
        left_s = _left(run, approval_id, until)
        async with only_waits(for_a_person=True):
            await asyncio.sleep(min(look_s, left_s))
        look_s = min(look_s * _LOOKS_LATER, _LAST_LOOK_S)
        # A stop, or a right that the person lost, ends the wait like any other work.
        await require_run_effect()


def _require_question_left(run: Any) -> None:
    """End the run by name when it asked its person as often as it may."""
    if not run.waits.may_ask():
        raise run.end(RunEnded(RunEnd.QUESTIONS_USED_UP))


@asynccontextmanager
async def _noted(
    run: Any, approval_id: str, tool: str, asked: Mapping[str, Any]
) -> AsyncIterator[float]:
    """The wait stands in the record of the run; yields how long it may last."""
    waits = getattr(run, "waits", None)
    if waits is None:
        yield math.inf
        return
    _require_question_left(run)
    await waits.begun(approval_id, tool, asked)
    try:
        with waits.place() as seconds:
            yield seconds
    except BaseException:
        waits.left(approval_id)
        raise
    # From here on nobody takes the call for one that still waits.
    await waits.over(approval_id)


def not_approved(state: QuestionState | None, approval_id: str) -> Any:
    """What the model reads for a question that ended without an approval, or ``None``."""
    if state is None or state not in _NOT_APPROVED:
        return None
    code, text = _NOT_APPROVED[state]
    details = {"approval_id": approval_id, "next_step": text}
    error = {"code": code, "source": "arbora", "message": text, "details": details}
    return {"ok": False, "error": {**error, "retryable": False}}


def keep_a_no(
    waits: Any,
    state: QuestionState | None,
    approval_id: str,
    tool: str,
    asked: Mapping[str, Any],
) -> None:
    """Remember what the person refused, so that the run does not ask for it again."""
    if waits is not None and state is QuestionState.DENIED:
        waits.refuse(approval_id, tool, asked)


def refused_before(tool: str, asked: Mapping[str, Any]) -> Any:
    """The answer to a call that the person refused in this run, or ``None``."""
    waits = getattr(current_run(), "waits", None)
    if waits is None or asked.get("plan_ref"):
        return None
    question = waits.refused_question(tool, asked)
    return question and not_approved(QuestionState.DENIED, question)


async def unless_refused(call: Call, tool: str, asked: Mapping[str, Any]) -> Any:
    """The answer of ``call``, or the no that the person gave to it in this run."""
    refused = refused_before(tool, asked)
    return await call(asked) if refused is None else refused


#: A plan that exists because the call asked for one is used under the same word.
_KEPT = ("op", "idempotency_key", "require_plan")


def approved_plan(asked: Mapping[str, Any], approval_id: str) -> dict[str, Any]:
    """The one call that the approval covers."""
    kept = {key: asked[key] for key in _KEPT if asked.get(key)}
    return {**kept, "plan_ref": plan_ref_of(approval_id), "execute": True}


async def after_decision(
    call: Call, tool: str, asked: Mapping[str, Any], payload: Any
) -> Any:
    """``payload``, or what became of the held call once its person decided.

    Only the first answer of a call waits. The approved plan is sent once, and its answer
    counts whatever it is.
    """
    ending, approval_id = ending_of(payload)
    run = _waiting_run()
    waits = getattr(run, "waits", None)
    if waits is not None:
        await waits.forget_left()
    if run is None or approval_id is None or ending is not CallEnding.ASKED:
        return payload
    if asked.get("plan_ref"):
        return payload
    async with (
        _shown(run, approval_id, asked),
        _noted(run, approval_id, tool, asked) as wait_s,
    ):
        state = await _decided(run, approval_id, wait_s)
        keep_a_no(waits, state, approval_id, tool, asked)
    if state is not QuestionState.APPROVED:
        return not_approved(state, approval_id) or payload
    return await call(approved_plan(asked, approval_id))
