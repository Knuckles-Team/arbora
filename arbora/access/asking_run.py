"""Whether the run that asked for something still stands behind it (ARBORA-OPS-R918.35).

A run asks for a change and ends; its person confirms the change afterwards. That holds for
a run that finished. A run that was cut off, stopped or failed did not finish what it began,
so nothing that it asked for, and no approval given for it, has an effect any more. The
engine's record of the run decides at the moment of use, so arbora withdraws nothing itself
and a host that dies leaves nothing behind that still works. A run that was put aside until
its person decides did not end.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.core.run_graph import PARENT_KEY
from arbora.core.run_record import RUN_ITEM, stops_of, waits_of
from arbora.security.run_tool_subset import asking_run_item

__all__ = ["RUN_ENDED", "RUN_UNFINISHED", "run_did_not_finish"]

#: The reason of the refusal, and what to do about it.
RUN_UNFINISHED = "run_did_not_finish"
RUN_ENDED = "The agent run that asked for this did not finish. Ask again."
_HELD = frozenset({"leased", "running"})


async def run_did_not_finish(
    items: Any, tenant: str, grant: Mapping[str, Any], now_ms: int
) -> bool:
    """Whether the run named in ``grant`` ended without finishing, or nobody holds it.

    A call from inside that very run needs no answer: its worker proves the claim at each
    effect. An engine that cannot be read raises, so the caller refuses for now.
    """
    item_id = str(grant.get("asked_by_run") or "")
    if not item_id or item_id == asking_run_item():
        return False
    item = await items.get(
        tenant=tenant, work_item_id=item_id, include_lease_expiry=True
    )
    status = str((item or {}).get("status") or "")
    if status in _HELD:
        return not await _is_on_its_way(items, tenant, item, now_ms)
    return status != "succeeded"


async def _is_on_its_way(
    items: Any, tenant: str, item: Mapping[str, Any], now_ms: int
) -> bool:
    """Whether a worker holds the run, or it waits for its person and goes on then."""
    if int(item.get("lease_expires_at_ms") or 0) > now_ms:
        return True
    return bool(waits_of(item)) and await _goes_on(items, tenant, item)


async def _goes_on(items: Any, tenant: str, item: Mapping[str, Any]) -> bool:
    """Whether a run that waits for its person goes on after the decision (ARBORA-PTE-R005.1).

    It does not when somebody asked it, or a run above it, to stop. The first run keeps the
    stops of the whole tree. A run above that ended or can not be found carries no step on.
    """
    line = [str(item.get("work_item_id") or "")]
    first = item
    while _stands(first) and (above := _above(first)):
        if above in line:
            return False
        line.append(above)
        first = await items.get(tenant=tenant, work_item_id=above) or {}
    return _stands(first) and stops_of(first).keys().isdisjoint(line)


def _stands(item: Mapping[str, Any]) -> bool:
    return item.get("status") in _HELD and not item.get("cancel_requested")


def _above(item: Mapping[str, Any]) -> str:
    """The record of the run whose graph this one is a step of; empty for a first run."""
    kept = (item.get("metadata") or {}).get(PARENT_KEY)
    return RUN_ITEM + str(kept["run_id"]) if isinstance(kept, Mapping) else ""
