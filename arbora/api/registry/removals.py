"""Which engine methods take stored data away (ARBORA-OPS-R867.13).

The engine catalog says of a method whether it changes data, not whether it removes some.
The name says it: a method with one of these words needs a plan and an approver, as every
operation of arbora that deletes something does.
"""

from __future__ import annotations

import re

__all__ = ["removes_data"]

_REMOVING = frozenset(
    {
        "delete",
        "drop",
        "erase",
        "evict",
        "purge",
        "remove",
        "retire",
        "tombstone",
        "truncate",
    }
)
_WORD = re.compile(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])")


def removes_data(name: str) -> bool:
    """Whether a method or an inner action of that name takes data away."""
    return any(word.lower() in _REMOVING for word in _WORD.findall(name))
