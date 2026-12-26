"""The end of the agent of a step, read from its own record (ARBORA-A2A-R043.10).

The run around a step waits for its agent in the same process. When that wait breaks, the
agent may still have done its work. Its record says how it ended: a worker writes the end,
and without one the lease passes and arbora ends the run as interrupted. A step is never
called failed as if nothing had happened while a change of it was made.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from types import MappingProxyType
from typing import Any

from arbora import work_items
from arbora.api.domain.a2a.models import A2ATask
from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.agent_names import OWN_WORK_SCOPE
from arbora.core.call_ending import CallEnding

from .run_questions import MAX_CALLS, calls_of
from .run_worker import INTERRUPTED, RESULT_NOT_KNOWN, TAKEN_OVER
from .task_projection import _ReplyUnavailable

__all__ = [
    "done_calls",
    "done_text",
    "has_ended",
    "reason_of",
    "recorded_end",
    "sent_calls",
    "step_task_id",
]

logger = logging.getLogger(__name__)

#: How often the record of the agent is read while nobody here works on it.
_LOOK_S = 1.0
#: Twice the lease of a run: by then its end is on the record, or nobody can write it.
_OPEN_S = 240.0
_ENDED = frozenset({"completed", "failed", "canceled", "rejected"})
_SENT = frozenset({CallEnding.OK, CallEnding.WITHHELD, CallEnding.UNKNOWN})
_NOT_KNOWN = MappingProxyType(
    {code: RESULT_NOT_KNOWN for code in (INTERRUPTED, TAKEN_OVER)}
)


def step_task_id(authority: Any, item_id: str, known: str) -> str:
    """The name of the task of an agent: the engine gives it for a planned run."""
    planned = authority.task_plan_config is not None and item_id
    return item_id if planned else known


def has_ended(task: A2ATask | None) -> bool:
    return task is not None and task.status.state.value in _ENDED


async def recorded_end(
    authority: Any,
    task_id: str,
    fault: Exception,
    require_own: Callable[[Mapping[str, Any]], None],
) -> A2ATask:
    """The task of the agent once its record has an end, as far as one comes.

    Raises ``fault`` when the engine holds no such run, so nothing had begun. A record that
    ``require_own`` refuses belongs to another run.
    """
    until = time.monotonic() + _OPEN_S
    while True:
        task, read = await _task_now(authority, task_id, require_own)
        if read and task is None:
            raise fault
        if has_ended(task) or time.monotonic() >= until:
            break
        await asyncio.sleep(_LOOK_S)
    if task is None:
        raise fault
    return task


def _item(authority: Any, task_id: str) -> dict[str, Any] | None:
    """The record of an own run, read with the right that started it."""
    owner = authority._owner_ref(authority._session(OWN_WORK_SCOPE))
    name = authority._work_item_id(task_id)
    item = work_items.get_work_item(authority.work_engine(), name)
    return item if item is not None and authority._owned(item, owner) else None


def _task(
    authority: Any, task_id: str, require_own: Callable[[Mapping[str, Any]], None]
) -> A2ATask | None:
    item = _item(authority, task_id)
    if item is None:
        return None
    require_own(item)
    task: A2ATask = authority.project_held(item, task_id=task_id)
    if not task.artifacts:
        try:
            read = authority.projection._persisted_artifacts(task_id, item=item)
            task.artifacts = read
        except _ReplyUnavailable:
            logger.warning("the reply of %s is not kept", task_id, exc_info=True)
    return task


async def _task_now(
    authority: Any, task_id: str, require_own: Callable[[Mapping[str, Any]], None]
) -> tuple[A2ATask | None, bool]:
    """The task, and whether the engine answered."""
    try:
        return await asyncio.to_thread(_task, authority, task_id, require_own), True
    except (OperationRefused, PermissionError):
        raise
    except Exception:
        logger.warning("the run %s of a step was not read", task_id, exc_info=True)
        return None, False


def reason_of(task: A2ATask) -> str:
    """The closed reason of an agent that delivered nothing."""
    code = str(task.metadata["arbora"].get("errorCode") or "FAILED")
    return _NOT_KNOWN.get(code, code) if has_ended(task) else RESULT_NOT_KNOWN


async def done_calls(authority: Any, task: A2ATask) -> dict[str, Any]:
    """What the agent sent with an approval, for the record of its step."""
    run_id = str(task.metadata["arbora"]["runId"])
    try:
        calls = await asyncio.to_thread(_calls, authority, task.id, run_id)
    except Exception:
        logger.warning("the calls of run %s were not read", run_id, exc_info=True)
        return {"unread": run_id}
    done = [_receipt(call, run_id) for call in calls if _was_sent(call)]
    return {"done": done} if done else {}


def _calls(authority: Any, task_id: str, run_id: str) -> Sequence[Mapping[str, Any]]:
    item = _item(authority, task_id)
    if item is None:
        raise RuntimeError("the record of the run is not there")
    return calls_of(authority._engine()[0], item, run_id)


def sent_calls(
    authority: Any, item: Mapping[str, Any], run_id: str
) -> list[Mapping[str, Any]]:
    """The approved calls that the run of ``item`` sent; refused when some may be missing."""
    calls = calls_of(authority._engine()[0], item, run_id)
    if len(calls) >= MAX_CALLS:
        raise RuntimeError("the run made more calls than one read shows")
    return [call for call in calls if _was_sent(call)]


def _was_sent(call: Mapping[str, Any]) -> bool:
    allowed = call.get("answers") or call.get("bypass_of")
    return bool(allowed) and call.get("outcome") in _SENT


def _receipt(call: Mapping[str, Any], run_id: str) -> dict[str, str]:
    named = {name: str(call.get(name) or "") for name in ("op", "server", "tool")}
    return {
        **named,
        "approval_id": str(call.get("answers") or ""),
        "outcome": str(call["outcome"]),
        "run_id": run_id,
    }


def done_text(details: Mapping[str, Any]) -> str:
    """What the next agent and the person read about it; empty without such a call."""
    if run_id := details.get("unread"):
        return f"Arbora could not read what its run {run_id} did."
    return _named(details.get("done") or ())


def _named(done: Sequence[Mapping[str, str]]) -> str:
    if not done:
        return ""
    told = ", ".join(map(_one, done))
    return f"Its agent sent these approved calls, so do not send them again: {told}."


def _one(call: Mapping[str, str]) -> str:
    what = f"{call['server']}/{call['tool']}" if call["tool"] else call["op"]
    unsure = "" if call["outcome"] == CallEnding.OK else ", answer not known"
    return f"{what} (approval {call['approval_id'] or 'by a rule'}{unsure})"
