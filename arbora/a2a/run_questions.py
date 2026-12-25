"""The questions that a run left for its person (ARBORA-A2A-R039).

A run can end while a person has not decided yet, or before the approved call was sent.
Such a run is not simply done. Its record keeps which questions it asked and did not get
to send; what became of each is read from the engine whenever somebody looks.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from arbora.api.invoke.asked_questions import QuestionState
from arbora.core.call_ending import CallEnding
from arbora.run_records import read_run_records
from arbora.security.proposer import proposer_of

__all__ = [
    "QUESTIONS_KEY",
    "bind_questions",
    "calls_of",
    "kept_questions",
    "open_questions",
    "questions_note",
    "says_open",
    "states_of",
]

logger = logging.getLogger(__name__)

#: Where the work item of a run keeps the questions that it ended with.
QUESTIONS_KEY = "a2a_questions"
#: A run asks at most 20 questions; each has the names of one call.
_MAX_QUESTIONS = 20
_MAX_CALLS = 5_000
_NAMES = ("op", "server", "tool")
_NOT_DONE_YET = frozenset({QuestionState.OPEN, QuestionState.APPROVED})
#: Endings after which the approval was not used, so the question stands as before.
_UNUSED = frozenset({CallEnding.ASKED, CallEnding.PLANNED, CallEnding.REFUSED})


def calls_of(engine: Any, item: Mapping[str, Any], run_id: str) -> list[dict[str, Any]]:
    """The calls that the record of the run holds, the first one first."""
    rows, _reader = read_run_records(
        engine,
        item,
        "e.event_type = 'tool_call'",
        "e.payload AS payload, e.at_ms AS at_ms ORDER BY e.at_ms LIMIT $limit",
        {"run_id": run_id, "limit": _MAX_CALLS},
    )
    return [json.loads(str(row["payload"])) for row in rows or ()]


def _left(calls: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """The questions of a run without those whose call it sent itself."""
    asked: dict[str, dict[str, str]] = {}
    for call in calls:
        if question := str(call.get("approval_id") or ""):
            names = {name: str(call.get(name) or "")[:256] for name in _NAMES}
            asked.setdefault(question, {"approval_id": question, **names})
        if call.get("answers") and call.get("outcome") not in _UNUSED:
            asked.pop(str(call["answers"]), None)
    return list(asked.values())[:_MAX_QUESTIONS]


async def questions_note(
    engine: Callable[[], Any], item: Mapping[str, Any], run_id: str
) -> dict[str, Any]:
    """What the work item keeps when the run ends; empty when nothing is left.

    The run has its answer already, so a record that can not be read is logged and does
    not end the run as failed.
    """
    try:
        left = _left(await asyncio.to_thread(calls_of, engine(), item, run_id))
    except Exception:
        logger.warning("the questions of run %s are not known", run_id, exc_info=True)
        return {}
    return {QUESTIONS_KEY: left} if left else {}


def kept_questions(metadata: Mapping[str, Any]) -> list[dict[str, str]]:
    """The questions in the metadata of a work item."""
    kept = metadata.get(QUESTIONS_KEY)
    return [dict(one) for one in kept] if isinstance(kept, list) else []


async def states_of(
    port: Any, session: Any, item: Mapping[str, Any]
) -> list[tuple[dict[str, str], QuestionState]]:
    """Each kept question of ``item`` and its state now, for the person of ``session``.

    A run that did not finish has no question that still counts.
    """
    kept = kept_questions(item.get("metadata") or {})
    if port is None or not kept or item.get("status") != "succeeded":
        return []
    principal, _kind = proposer_of(session)
    run_item = str(item.get("work_item_id") or "")
    found = [
        (
            one,
            await port.state(session.tenant, principal, run_item, one["approval_id"]),
        )
        for one in kept
    ]
    return [(one, state) for one, state in found if state is not None]


def says_open(count: int) -> str:
    """What a person reads about a run that ended with questions."""
    if count == 1:
        return "Ended, 1 question to you is open."
    return f"Ended, {count} questions to you are open."


async def open_questions(
    port: Any, session: Any, item: Mapping[str, Any]
) -> dict[str, Any]:
    """The public facts of a run with open questions; empty for any other run."""
    states = await states_of(port, session, item)
    still = [
        {**one, "state": state.value} for one, state in states if state in _NOT_DONE_YET
    ]
    if not still:
        return {}
    return {"openQuestions": still, "message": says_open(len(still))}


def _run_of(authority: Any, session: Any, item_id: str) -> str:
    """The run id of a work item; an item that the engine named holds it."""
    prefix = "workitem:orchestrator:"
    if item_id.startswith(prefix):
        return item_id.removeprefix(prefix)
    works = authority.work_engine().work_items
    item = works.get(tenant=session.tenant, work_item_id=item_id) or {}
    return str((item.get("metadata") or {}).get("a2a_run_id") or item_id)


def bind_questions(authority: Any, services: Any) -> None:
    """Join the runs of ``authority`` with the plans and the calls of the operations."""
    from arbora.agent_runs import record_run_event
    from arbora.api.invoke.asked_questions import AskedQuestions
    from arbora.security.session import use_session

    def keep(session: Any, item_id: str, event: Mapping[str, Any]) -> None:
        with use_session(session):
            run_id = _run_of(authority, session, item_id)
            record_run_event(
                {**event, "run_id": run_id}, engine_provider=authority.engine
            )

    async def write(session: Any, item_id: str, event: Mapping[str, Any]) -> None:
        await asyncio.to_thread(keep, session, item_id, event)

    authority.questions = AskedQuestions(services.plans.leases)
    services.answered_calls.bind(write)
