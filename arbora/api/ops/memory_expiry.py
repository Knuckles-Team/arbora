"""Memory entries with an end time (ARBORA-OPS-R934).

The engine's KV entries have no end time of their own, so an entry that ends keeps it
beside its value. Every read asks here, so an ended entry is never returned, also when
nothing has removed it yet.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

#: The keys of an entry that ends. No caller's value may have them.
_ENDS, _HELD, _WRITE = "$ends_at_ms", "$held", "$write"
#: One write looks for ended entries in at most this many pages of this size.
SWEEP_PAGES, SWEEP_LIMIT = 20, 200

Send = Callable[[str, dict[str, Any], str | None], Awaitable[Any]]


def now_ms(context: Any) -> int:
    clock = context.services.get("clock")
    return int(clock()) if clock is not None else time.time_ns() // 1_000_000


def reserved(value: Mapping[str, Any]) -> bool:
    """Whether a caller's value uses a key that marks the end of an entry."""
    return not {_ENDS, _HELD, _WRITE}.isdisjoint(value)


def write_mark(value: Mapping[str, Any], seconds: int, key: str | None) -> str:
    """Names one write request, so its repetition is known although the time moved on."""
    raw = json.dumps([key, seconds, dict(value)], sort_keys=True)
    return hashlib.sha256(raw.encode()).hexdigest() if key else ""


def with_end(
    value: Mapping[str, Any], seconds: int, now: int, mark: str
) -> dict[str, Any]:
    """The stored form of a value that ends ``seconds`` after ``now``."""
    return {_ENDS: now + seconds * 1_000, _HELD: dict(value), _WRITE: mark}


def written_by(stored: Mapping[str, Any], mark: str) -> bool:
    return bool(mark) and stored.get(_WRITE) == mark


def ended(stored: Mapping[str, Any], now: int) -> bool:
    return _ENDS in stored and int(stored[_ENDS]) <= now


def held(stored: Mapping[str, Any]) -> tuple[dict[str, Any], int | None]:
    """The caller's value and the time at which it ends, if it does."""
    if _ENDS not in stored:
        return dict(stored), None
    return dict(stored.get(_HELD) or {}), int(stored[_ENDS])


async def empty_ended(
    entries: Sequence[tuple[str, Mapping[str, Any], int]],
    now: int,
    encode: Callable[[Mapping[str, Any]], bytes],
    swap: Send,
    key: str | None,
) -> int:
    """Take the content out of ended entries; an entry written meanwhile stays as it is.

    The engine deletes without a version check, which could lose a newer entry, so an
    ended entry is replaced by an empty one at the version that was read.
    """
    emptied = 0
    for name, stored, version in entries:
        if not ended(stored, now) or _HELD not in stored:
            continue
        await swap(
            "KvCas",
            {
                "key": name,
                "expected_version": version,
                "new": encode({_ENDS: stored[_ENDS], _WRITE: stored.get(_WRITE, "")}),
            },
            f"{key}:ended:{name}:{version}" if key else None,
        )
        emptied += 1
    return emptied
