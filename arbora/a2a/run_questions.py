"""The questions that a run left for its person (ARBORA-A2A-R039).

A run can end while a person has not decided yet, or before the approved call was sent.
Such a run is not simply done, and neither is one with a call whose end nobody knows
(ARBORA-A2A-R039.1). Its record keeps which questions it asked and did not get
to send; what became of each is read from the engine whenever somebody looks.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from types import MappingProxyType
from typing import Any

from arbora.api.invoke.asked_questions import QuestionState
from arbora.core.call_ending import CallEnding
from arbora.run_records import read_run_records
from arbora.security.proposer import proposer_of
from arbora.work_items import waits_of

__all__ = [
    "DOUBTS_KEY",
    "QUESTIONS_KEY",
    "bind_questions",
    "calls_of",
    "kept_questions",
    "open_questions",
    "questions_note",
    "says_doubts",
    "says_open",
    "states_of",
]

logger = logging.getLogger(__name__)

#: Where the work item of a run keeps the questions that it ended with.
QUESTIONS_KEY = "a2a_questions"
#: Where it keeps the calls whose end nobody knows, and that its record can not be read.
DOUBTS_KEY = "a2a_doubts"
_MAX_NAMED = 20
_UNKNOWN = CallEnding.UNKNOWN.value
#: A run asks at most 20 questions; each has the names of one call.
_MAX_QUESTIONS = 20
MAX_CALLS = 5_000
_NAMES = ("op", "server", "tool")
#: The states of a run in the engine while it works, waits or was put aside.
_WORKS = frozenset({"leased", "running"})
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
        {"run_id": run_id, "limit": MAX_CALLS},
    )
    if rows is None:
        raise RuntimeError("the engine has no answer about the calls of a run")
    return [json.loads(str(row["payload"])) for row in rows]


def _names_of(call: Mapping[str, Any]) -> dict[str, str]:
    return {name: str(call.get(name) or "")[:256] for name in _NAMES}


def _doubts_note(calls: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """The calls of which nobody knows whether they were done; empty without one."""
    lost = [_names_of(call) for call in calls if call.get("outcome") == _UNKNOWN]
    note = {"record_unread": False, "calls": lost[:_MAX_NAMED], "count": len(lost)}
    return {DOUBTS_KEY: note} if lost else {}


def _left(calls: Sequence[Mapping[str, Any]]) -> list[dict[str, str]]:
    """The questions of a run without those whose call it sent itself."""
    asked: dict[str, dict[str, str]] = {}
    for call in calls:
        if question := str(call.get("approval_id") or ""):
            asked.setdefault(question, {"approval_id": question, **_names_of(call)})
        if call.get("answers") and call.get("outcome") not in _UNUSED:
            asked.pop(str(call["answers"]), None)
    return list(asked.values())[:_MAX_QUESTIONS]


async def questions_note(
    engine: Callable[[], Any], item: Mapping[str, Any], run_id: str
) -> dict[str, Any]:
    """What the work item keeps when the run ends; empty when nothing is left to say.

    The run has its answer already, so a record that can not be read does not end the run
    as failed. The work item says so, because questions and lost calls may be missing.
    """
    try:
        calls = await asyncio.to_thread(calls_of, engine(), item, run_id)
    except Exception:
        logger.warning("the calls of run %s are not known", run_id, exc_info=True)
        return {DOUBTS_KEY: {"record_unread": True, "calls": [], "count": 0}}
    left = _left(calls)
    return {**({QUESTIONS_KEY: left} if left else {}), **_doubts_note(calls)}


def kept_questions(metadata: Mapping[str, Any]) -> list[dict[str, str]]:
    """The questions in the metadata of a work item."""
    kept = metadata.get(QUESTIONS_KEY)
    return [dict(one) for one in kept] if isinstance(kept, list) else []


async def states_of(
    port: Any, session: Any, item: Mapping[str, Any]
) -> list[tuple[dict[str, str], QuestionState]]:
    """Each question of ``item`` and its state now, for the person of ``session``.

    A finished run kept those that it left; a working one names those that it waits for. A
    run that ended without finishing has no question that still counts.
    """
    if port is None:
        return []
    read = _READS.get(str(item.get("status")))
    return [] if read is None else await read(port, session, item)


async def _left_open(
    port: Any, session: Any, item: Mapping[str, Any]
) -> list[tuple[dict[str, str], QuestionState]]:
    kept = kept_questions(item.get("metadata") or {})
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


async def _waited_for(
    port: Any, session: Any, item: Mapping[str, Any]
) -> list[tuple[dict[str, str], QuestionState]]:
    principal, _kind = proposer_of(session)
    run_item = str(item.get("work_item_id") or "")
    found = [
        await port.shown(session.tenant, principal, run_item, one)
        for one in list(waits_of(item))[:_MAX_QUESTIONS]
    ]
    return [(names, state) for names, state in found if state is not None]


#: How the questions of a run are read, by its status; any other run has none that count.
_READS = MappingProxyType(
    {"succeeded": _left_open, **dict.fromkeys(_WORKS, _waited_for)}
)


def says_doubts(count: int, unread: bool) -> str:
    """What a person reads about a run whose calls arbora does not fully know."""
    if unread:
        return "The record of its calls can not be read, so look at what it did."
    if count == 1:
        return "Nobody knows how 1 call ended, so look there before you repeat it."
    return f"Nobody knows how {count} calls ended, so look there before you repeat one."


def _doubts(item: Mapping[str, Any]) -> dict[str, Any]:
    """What arbora does not know about a finished run, with a sentence for its person."""
    held = (item.get("metadata") or {}).get(DOUBTS_KEY)
    if not isinstance(held, Mapping) or item.get("status") != "succeeded":
        return {}
    unread = held["record_unread"] is True
    return {
        "unknownCalls": list(held["calls"]),
        "recordUnread": unread,
        "message": says_doubts(int(held["count"]), unread),
    }


def _says_now(item: Mapping[str, Any], count: int) -> str:
    """The same for a run that ended, or that waits for the decision."""
    if item.get("status") in _WORKS:
        return f"Waits for your decision, open questions: {count}."
    return says_open(count)


def says_open(count: int) -> str:
    """What a person reads about a run that ended with questions."""
    if count == 1:
        return "Ended, 1 question to you is open."
    return f"Ended, {count} questions to you are open."


async def open_questions(
    port: Any, session: Any, item: Mapping[str, Any]
) -> dict[str, Any]:
    """What a run waits for or left: open questions, and calls whose end nobody knows.

    It is empty for a run that is simply done or that waits for nobody.
    """
    facts = _doubts(item)
    states = await states_of(port, session, item)
    still = [
        {**one, "state": state.value} for one, state in states if state in _NOT_DONE_YET
    ]
    if not still:
        return facts
    said = _says_now(item, len(still))
    told = " ".join(filter(None, (said, facts.get("message"))))
    return {**facts, "openQuestions": still, "message": told}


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
