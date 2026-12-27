"""What a person reads before and after they delete a memory (ARBORA-FLEET-R170.9)."""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType

__all__ = ["DELETED", "said_before"]

DELETED = (
    "Deleted: no search or run finds it any more. "
    "A copy stays in the store's journal file."
)
_BEFORE: Mapping[str, str] = MappingProxyType(
    {
        "memories.correct": f"The earlier text is deleted. {DELETED}",
        "memories.delete": DELETED,
    }
)


def said_before(op_id: str) -> dict[str, str]:
    """What the preview and the open question of an operation say about its end."""
    return {"afterwards": _BEFORE[op_id]} if op_id in _BEFORE else {}
