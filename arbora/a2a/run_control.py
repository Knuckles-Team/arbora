"""The stop of one run, by its person or by an administrator (ARBORA-CAPACITY-R756.6).

Who may stop a run is asked here and again by the engine. An administrator sees that the
run stops, and nothing of what it was asked or answered.
"""

from __future__ import annotations

import asyncio
from functools import partial
from typing import Any

from arbora import work_items
from arbora.api.domain.a2a.models import A2ATask
from arbora.core.a2a_errors import (
    A2ATaskEnded,
    A2ATaskNotCancelable,
    A2ATaskUnknown,
)
from arbora.core.agent_names import OWN_WORK_SCOPE
from arbora.run_origin import controls_every_run

from .agent_start import root_of
from .run_lifecycle import _TERMINAL
from .run_stop import stop_anywhere

__all__ = ["cancel_run"]

#: How long the answer to a stop waits for the end of a run of this process.
_STOP_WAIT_SECONDS = 5.0
_REFUSED = "A2A task is not cancelable"


def _run_of_anybody(authority: Any, task_id: str) -> dict[str, Any] | None:
    """A run of the tenant for an administrator; ``None`` for everybody else."""
    if not controls_every_run(authority._session(OWN_WORK_SCOPE)):
        return None
    # Every other read hides the runs of other people.
    runs = work_items.own_runs(authority.work_engine())
    item = work_items.get_work_item(runs, authority._work_item_id(task_id))
    return _held(authority, item)


def _held(authority: Any, item: Any) -> dict[str, Any] | None:
    """The item when it is a run of this authority, whoever owns it."""
    return item if authority._owned(item, work_items.owner_ref_of(item)) else None


def _controlled(authority: Any, task_id: str) -> tuple[dict[str, Any], bool]:
    """The run that the caller may stop, and whether it is their own."""
    own = authority._authorized_item(task_id, OWN_WORK_SCOPE)
    item = own or _run_of_anybody(authority, task_id)
    if item is None:
        raise A2ATaskUnknown(_REFUSED)
    return item, own is not None


def _shown(authority: Any, item: Any, task_id: str, own: bool) -> A2ATask:
    task = authority.project_held(item, task_id=task_id)
    if own:
        return task
    # The state is all that an administrator needs, and all that they get.
    return A2ATask(
        id=task.id,
        context_id=task.context_id,
        status=task.status,
        metadata={"arbora": {}},
    )


async def _request_cancel(work_engine: Any, item_id: str) -> str:
    """``cancelled``, or ``in_flight`` while a worker holds the item; else a refusal."""
    outcome = await asyncio.to_thread(work_items.request_cancel, work_engine, item_id)
    if outcome not in {"cancelled", "in_flight"}:
        raise A2ATaskNotCancelable(_REFUSED)
    return outcome


def _first_of(authority: Any, held: Any, own: bool) -> dict[str, Any] | None:
    """The first run of the tree of ``held``."""
    root, session = root_of(held, ""), authority._session(OWN_WORK_SCOPE)
    if own:
        return authority._admitted_item(authority.work_engine(), session, root)
    return _first_of_anybody(authority, session, root)


def _first_of_anybody(authority: Any, session: Any, root: str) -> dict[str, Any] | None:
    """The first run of another person's tree, for an administrator."""
    if not controls_every_run(session):
        return None
    runs = work_items.own_runs(authority.work_engine())
    return _held(authority, authority._admitted_item(runs, session, root))


async def _stop_working(authority: Any, held: Any, task_id: str, own: bool) -> A2ATask:
    """Stop a run that a worker holds; the answer says when it has not ended yet.

    The run of this process is told at once, and the answer waits a short time for its
    end. A worker in another process stops before its next step, so the task then reads
    ``stopRequested`` and still ``working``.
    """
    engine = authority.work_engine()
    first = partial(_first_of, authority, held, own)
    await stop_anywhere(
        authority.runs.stops, engine, held, first, wait_s=_STOP_WAIT_SECONDS
    )
    item, _own = await asyncio.to_thread(_controlled, authority, task_id)
    task = _shown(authority, item, task_id, own)
    if item.get("status") not in _TERMINAL:
        task.metadata["arbora"]["stopRequested"] = True
    return task


async def cancel_run(authority: Any, task_id: str) -> A2ATask:
    session = authority._session(OWN_WORK_SCOPE)
    item, own = await asyncio.to_thread(_controlled, authority, task_id)
    run_id = str(item["metadata"].get("a2a_run_id") or task_id)
    if item.get("status") == "cancelled":
        authority._origins.revoke(session, run_id)
        return _shown(authority, item, task_id, own)
    if item.get("status") in _TERMINAL:
        raise A2ATaskEnded(_REFUSED)
    engine, item_id = authority.work_engine(), authority._work_item_id(task_id)
    outcome = await _request_cancel(engine, item_id)
    authority._origins.revoke(session, run_id)
    if outcome == "in_flight":
        return await _stop_working(authority, item, task_id, own)
    await authority.runs._publish(
        item_id,
        None,
        task_id=task_id,
        context_id=str(item["metadata"].get("a2a_context_id") or ""),
        kind="status-update",
        state="canceled",
        final=True,
    )
    current, _own = await asyncio.to_thread(_controlled, authority, task_id)
    return _shown(authority, current, task_id, own)
