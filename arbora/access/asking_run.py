"""Whether the run that asked for something still stands behind it (ARBORA-OPS-R918.35).

A run asks for a change and ends; its person confirms the change afterwards. That holds for
a run that finished. A run that was cut off, stopped or failed did not finish what it began,
so nothing that it asked for, and no approval given for it, has an effect any more. The
engine's record of the run decides at the moment of use, so arbora withdraws nothing itself
and a host that dies leaves nothing behind that still works.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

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
        return int(item.get("lease_expires_at_ms") or 0) <= now_ms
    return status != "succeeded"
