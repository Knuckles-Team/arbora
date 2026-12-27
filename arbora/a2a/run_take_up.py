"""A paused run goes on after a restart of arbora (ARBORA-CAPACITY-R756.2).

A pause stands in the record of the first run of a tree. When arbora stops in a pause, the
hold of each run passes and nobody works on the tree. It stays paused: it holds no place
and no lease. When its person resumes it, this process takes up the first run, and that one
its steps. A run then begins anew under its own id. The steps that ended are read from
their records, so none of them is done again.

A run that had already sent an approved call is never begun anew. It ends as interrupted
and names the call, because nobody may send it twice.

A run that is cut off outside of a pause ends as interrupted (ARBORA-A2A-R001.2.2.4).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Mapping
from typing import Any

from arbora import work_items
from arbora.core.run_end import CANCELLED, RunEnd

from .agent_start import ROOT_KEY
from .agent_steps import note_item
from .run_worker import INTERRUPTED

__all__ = [
    "FILES_KEY",
    "end_of_left",
    "files_part",
    "go_on_after_restart",
    "step_again",
]

logger = logging.getLogger(__name__)

#: Marks a run that was started with files; the record does not hold them.
FILES_KEY = "a2a_with_files"
_HELD = frozenset({"leased", "running"})
_HOLD_MS = int(work_items.RUN_HOLD_SECONDS * 1000)
#: How often an item is looked at while the hold of a dead worker passes.
_LOOK_S = 1.0


def files_part(media: Any) -> dict[str, bool]:
    """What the record of a run says about the files that it was started with."""
    return {FILES_KEY: True} if media else {}


def _own(item: Mapping[str, Any]) -> str:
    return str(item["work_item_id"])


def _is_held_back(item: Mapping[str, Any]) -> bool:
    """Whether the run is paused, or waits for its person and then never begins anew."""
    return work_items.paused_at(item) is not None or bool(work_items.waits_of(item))


def _was_left_in_pause(item: Mapping[str, Any]) -> bool:
    """Whether nobody renewed the hold of a first run after its last pause had ended."""
    ended = work_items.pause_ends_of(item).get(_own(item))
    until = item.get("lease_expires_at_ms")
    if ended is None or _is_held_back(item):
        return False
    return isinstance(until, int) and until - _HOLD_MS <= ended


def _of_a_paused_tree(first: Mapping[str, Any] | None) -> bool:
    """Whether the first run, which has not ended, takes up its steps itself."""
    if first is None or first.get("status") not in _HELD:
        return False
    own = _own(first)
    return own in work_items.pauses_of(first) or own in work_items.pause_ends_of(first)


def end_of_left(
    item: Mapping[str, Any],
    first_of: Callable[[str], Mapping[str, Any] | None],
    too_long: Callable[[int], bool],
    now_ms: int,
) -> str | None:
    """Why arbora ends a run that no process holds; ``None`` when it is left as it is.

    ``first_of`` reads the first run of a tree by its id.
    """
    root = str((item.get("metadata") or {}).get(ROOT_KEY) or "")
    if root:
        return None if _of_a_paused_tree(first_of(root)) else INTERRUPTED
    if _own(item) in work_items.stops_of(item):
        return CANCELLED
    since = work_items.paused_at(item)
    if since is not None:
        return RunEnd.PAUSED_TOO_LONG if too_long(since) else None
    return INTERRUPTED if _is_given_up(item, now_ms) else None


def _is_given_up(item: Mapping[str, Any], now_ms: int) -> bool:
    """Whether the run is over; one that waits for its person goes on after the decision."""
    return not work_items.waits_of(item) and _is_over(item, now_ms)


def _is_over(item: Mapping[str, Any], now_ms: int) -> bool:
    """Whether nobody takes the run up any more; a resume has the time of two holds."""
    ended = work_items.pause_ends_of(item).get(_own(item), 0)
    return not _was_left_in_pause(item) or now_ms - ended > 2 * _HOLD_MS


async def go_on_after_restart(authority: Any, item_id: str, *, session: Any) -> None:
    """Take up the first run of a tree that was resumed, when no process works on it."""
    free = await _free(authority, item_id, _was_left_in_pause)
    item = _if_own(authority, free, session)
    if item is not None:
        logger.warning("run %s goes on after a restart in its pause", item_id)
        await _begin_anew(authority, item, session)


async def step_again(authority: Any, step: Any, task_id: str, session: Any) -> Any:
    """The task of an agent that the run had started before the restart, or ``None``.

    Only a run that begins anew has one. A finished agent is read from its record. One
    that was cut off begins anew once its hold has passed: the run is the only one that
    starts its steps, and its earlier process is gone.
    """
    if step is None or not _begins_anew():
        return None
    engine = authority.work_engine()
    item = await asyncio.to_thread(authority._admitted_item, engine, session, task_id)
    if item is None or not authority._owned(item, authority._owner_ref(session)):
        return None
    note_item(step, item)
    left = await _free(authority, _own(item), lambda _item: True)
    if left is not None:
        await _begin_anew(authority, left, session)
    return await authority.get(_own(item).removeprefix(work_items.RUN_ITEM))


def _begins_anew() -> bool:
    from arbora.agent_runs import NATIVE_RUN

    scope = NATIVE_RUN.get()
    claim = {} if scope is None else scope.ownership.claim
    return bool(claim.get(work_items.BEGINS_ANEW))


def _held_item(authority: Any, item_id: str) -> Mapping[str, Any] | None:
    runs = work_items.own_runs(authority.work_engine())
    return work_items.get_work_item(runs, item_id)


async def _free(
    authority: Any, item_id: str, still: Callable[[Mapping[str, Any]], bool]
) -> Mapping[str, Any] | None:
    """The item once no worker holds it; ``None`` when it has a worker or an end."""
    while True:
        item = await asyncio.to_thread(_held_item, authority, item_id)
        if item is None or authority.runs.stops.works_on(item_id):
            return None
        if item.get("status") not in _HELD:
            return item if item.get("status") == "ready" else None
        if not still(item):
            return None
        left_ms = int(item.get("lease_expires_at_ms") or 0) - time.time() * 1000
        if left_ms <= 0:
            return item
        await asyncio.sleep(min(_LOOK_S, left_ms / 1000))


def _if_own(
    authority: Any, item: Mapping[str, Any] | None, session: Any
) -> Mapping[str, Any] | None:
    """The run for its own person only: it never works with an administrator's rights."""
    return item if authority._owned(item, authority._owner_ref(session)) else None


async def _begin_anew(authority: Any, item: Mapping[str, Any], session: Any) -> Any:
    ends = await _may_not_begin_anew(authority, item)
    return await authority.runs.run_again(
        authority.work_engine(), item, session=session, ends=ends
    )


async def _may_not_begin_anew(authority: Any, item: Mapping[str, Any]) -> bool:
    """Whether the run sent an approved call, or needs files that nobody has any more."""
    from .step_ends import sent_calls

    metadata = item.get("metadata") or {}
    if metadata.get(FILES_KEY):
        return True
    run_id = work_items.run_id_of(item)
    try:
        return bool(await asyncio.to_thread(sent_calls, authority, item, run_id))
    except Exception:  # nobody can say what the run did
        logger.warning("the calls of run %s were not read", run_id, exc_info=True)
        return True
