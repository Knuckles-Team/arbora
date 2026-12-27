"""What the record of a run says about its tree: which runs stop, and which wait.

Every layer that reads the record of a run reads these notes here.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = [
    "RUN_ITEM",
    "STOP_KEY",
    "WAITS_KEY",
    "stops_of",
    "texts_of",
    "times_of",
    "waits_of",
]

#: What stands before the id of a run in the id of its item, when arbora gave it.
RUN_ITEM = "workitem:orchestrator:"
#: The metadata key of the runs of a tree whose person asked them to stop (ARBORA-CAPACITY-R756.5).
STOP_KEY = "arbora_stopped_runs"
#: The questions that the calls of a run wait for (ARBORA-PTE-R005.1), on its own item:
#: the id of the approval to a digest of the call. Only the holder of the run writes it.
WAITS_KEY = "arbora_waits"


def stops_of(first: Mapping[str, Any]) -> dict[str, int]:
    """The runs of a tree that were asked to stop, from the WorkItem of its first run."""
    return times_of(first, STOP_KEY)


def waits_of(item: Mapping[str, Any]) -> dict[str, str]:
    """The questions that a run waits for, with the digest of each call."""
    return texts_of(item, WAITS_KEY)


def texts_of(item: Mapping[str, Any], key: str) -> dict[str, str]:
    kept = (item.get("metadata") or {}).get(key)
    return dict(kept) if isinstance(kept, Mapping) else {}


def times_of(first: Mapping[str, Any], key: str) -> dict[str, int]:
    kept = (first.get("metadata") or {}).get(key)
    if not isinstance(kept, Mapping):
        return {}
    return {str(item): since for item, since in kept.items() if type(since) is int}
