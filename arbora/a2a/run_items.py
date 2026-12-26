"""The durable item of a run, found by the id of the run."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora import work_items
from arbora.core.all_pages import all_pages_now

__all__ = ["item_of_run"]

_KIND = "orchestrator_task"


def item_of_run(
    work_engine: Any,
    tenant: str,
    run_id: str,
    *,
    item_id: str,
    match: Mapping[str, Any],
) -> dict[str, Any] | None:
    """The item of ``run_id``: ``item_id`` when arbora gave it, else the one that says so.

    The engine gives a planned run the id of its item. So only the record names the run,
    and a page of the engine can be empty although a later one has it.
    """
    if item_id:
        return work_items.get_work_item(work_engine, item_id)

    def read(cursor: str | None) -> Any:
        return work_engine.work_items.list(
            tenant=tenant,
            kind=_KIND,
            metadata_match={**match, "a2a_run_id": run_id},
            cursor=cursor,
            limit=1,
        )

    return next((row for page in all_pages_now(read) for row in page["items"]), None)
