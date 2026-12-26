"""Where a run stands in the tree of its runs, by the records of the runs themselves.

The run whose graph has a step names the child, and the child's record names that run
(ARBORA-A2A-R043). So one run finds its first one record by record, however many other
runs the person has (ARBORA-CAPACITY-R756.1).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Any

from arbora import work_items
from arbora.core.run_graph import PARENT_KEY

__all__ = [
    "RUNNING_STATUSES",
    "RunTrees",
    "line_of",
    "parent_of",
    "paused_in",
    "run_id_of",
]

#: The WorkItem statuses of a run that is executing.
RUNNING_STATUSES = frozenset({"leased", "running"})

Item = Mapping[str, Any]


def run_id_of(item: Item) -> str:
    kept = (item.get("metadata") or {}).get("a2a_run_id")
    return str(kept or str(item.get("work_item_id") or "").removeprefix("work-item:"))


def parent_of(item: Item) -> str:
    """The run whose graph this item is a step of; empty for a first run."""
    kept = (item.get("metadata") or {}).get(PARENT_KEY)
    return str(kept["run_id"]) if isinstance(kept, Mapping) else ""


def line_of(item: Item, running: Callable[[str], Item | None]) -> list[Item]:
    """``item``, then the run above it, up to the first one that still runs."""
    line, above = [item], running(parent_of(item))
    while above is not None and above not in line:
        line.append(above)
        above = running(parent_of(above))
    return line


def paused_in(line: list[Item]) -> list[str]:
    """The runs whose pause holds the first of ``line``, itself first."""
    kept = work_items.pauses_of(line[-1])
    return [run_id_of(one) for one in line if str(one.get("work_item_id")) in kept]


class RunTrees:
    """The trees among items that were read already."""

    def __init__(self, items: Iterable[Item]) -> None:
        self._runs = {run_id_of(item): item for item in items}

    def paused_by(self, item: Item) -> list[str]:
        return paused_in(line_of(item, self._runs.get))
