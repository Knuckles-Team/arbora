"""Names near to one that does not exist (ARBORA-FLEET-R170.4)."""

from __future__ import annotations

import re
from collections.abc import Iterable
from difflib import SequenceMatcher
from heapq import nlargest

__all__ = ["MOST_NEAR", "nearest"]

MOST_NEAR = 5
_LEAST = 0.45
#: How many names are compared letter by letter; a door has thousands of them.
_COMPARED = 40
_PARTS = re.compile(r"[a-z0-9]+")


def _pairs(name: str) -> set[str]:
    return {name[at : at + 2] for at in range(len(name) - 1)}


def _overlap(one: set[str], other: set[str]) -> float:
    return 2 * len(one & other) / (len(one) + len(other) or 1)


def _likeness(asked: str, name: str) -> float:
    """How near two names are: by their letters or by the words they share."""
    letters = SequenceMatcher(None, asked, name, autojunk=False).ratio()
    words = _overlap(set(_PARTS.findall(asked)), set(_PARTS.findall(name)))
    return max(letters, words)


def nearest(asked: str, names: Iterable[str], *, most: int = MOST_NEAR) -> list[str]:
    """The names most like ``asked``, best first; none when nothing is like it.

    The caller gives only names that the person may see.
    """
    wanted = asked.strip().lower()[:256]
    pairs = _pairs(wanted)
    rough = nlargest(
        _COMPARED, sorted(set(names)), key=lambda n: _overlap(pairs, _pairs(n.lower()))
    )
    scored = ((_likeness(wanted, name.lower()), name) for name in rough)
    near = sorted((-score, name) for score, name in scored if score >= _LEAST)
    return [name for _score, name in near[:most]]
