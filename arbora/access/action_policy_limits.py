"""What limits a rule of the action policy: its end and its target cap.

One reader serves the check that a rule widens the cap and the cap itself, so the two
never disagree (ARBORA-IDENTITY-R019.10).
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any

__all__ = [
    "cap_text",
    "cap_widens",
    "counts_targets",
    "is_rate",
    "longest_window",
    "read_cap",
    "rule_end",
]

#: The furthest end of a rule at the moment it is read: 30 days.
MAX_RULE_LIFETIME_S = 30 * 24 * 3600.0


def rule_end(until: Any, *, unattended: bool, now: float) -> float | None:
    """The end of a rule in seconds, or None for a rule without an end.

    Raises ``ValueError`` for a value that is no RFC 3339 time with an offset, for an
    end more than ``MAX_RULE_LIFETIME_S`` ahead, and for an end on a rule that is not
    ``unattended``: a person lifts a restriction, not the clock.
    """
    if until is None:
        return None
    if not unattended:
        raise ValueError("a policy rule that restricts cannot end by itself")
    if not isinstance(until, str):
        raise ValueError("the end of a policy rule is not a quoted text")
    end = datetime.fromisoformat(until)
    if end.tzinfo is None:
        raise ValueError("the end of a policy rule has no offset")
    if end.timestamp() > now + MAX_RULE_LIFETIME_S:
        raise ValueError("the end of a policy rule is too far ahead")
    return end.timestamp()


def read_cap(cap: Any) -> tuple[float, float] | None:
    """The targets a cap admits and its window in seconds, or None if unreadable.

    No target count, or one that is not positive, admits any number of targets.
    """
    try:
        targets = int(cap.get("max_targets", 0))
        window_s = float(cap.get("window_s", 3600))
    except (AttributeError, OverflowError, TypeError, ValueError):
        return None
    if not math.isfinite(window_s) or window_s <= 0:
        return None
    return (targets if targets > 0 else math.inf), window_s


def is_rate(limit: Any) -> bool:
    """Whether ``limit`` states a number of actions and a window that can be counted."""
    try:
        count, window_s = int(limit["max"]), float(limit.get("window_s", 3600))
    except (AttributeError, KeyError, OverflowError, TypeError, ValueError):
        return False
    return count >= 0 and math.isfinite(window_s) and window_s > 0


def longest_window(*limits: Any) -> float:
    """The seconds that the decisions of these limits go back; all time if unreadable."""
    try:
        return max(float(limit.get("window_s", 3600)) for limit in limits)
    except (AttributeError, OverflowError, TypeError, ValueError):
        return math.inf


def cap_widens(cap: Any, default: Any) -> bool:
    """Whether ``cap`` admits more than ``default``, or one of them is unreadable."""
    own, usual = read_cap(cap), read_cap(default or {})
    if own is None or usual is None:
        return True
    if math.isinf(usual[0]):
        return False  # the default admits any number already
    return own[0] > usual[0] or own[1] < usual[1]


def counts_targets(cap: Any) -> bool:
    """Whether ``cap`` sets a number of targets that the ledger must be read for."""
    read = read_cap(cap)
    return read is not None and math.isfinite(read[0])


def cap_text(cap: Any) -> str:
    """The cap in words, for the reason of a held action."""
    if read_cap(cap) is None:
        return "the cap cannot be read"
    return f"{cap.get('max_targets')} targets/{cap.get('window_s', 3600)}s"
