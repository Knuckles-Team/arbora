"""Errors of the A2A task authority that more than one unit raises or reads."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .run_limit_fields import RUN_LIMIT_NOT_ENFORCED

__all__ = [
    "A2ADelegationUnavailable",
    "A2AIdempotencyConflict",
    "A2ARunLimitNotEnforced",
    "A2ARunLimitReached",
    "A2ATaskEnded",
    "A2ATaskIdInvalid",
    "A2ATaskNotCancelable",
    "A2ATaskUnknown",
]


class A2ATaskIdInvalid(ValueError):
    """The text is no id of an A2A task, so no task can have it."""


class A2ATaskNotCancelable(RuntimeError):
    """A task is unknown, terminal, or held by a non-cancelable authority."""


class A2ATaskUnknown(A2ATaskNotCancelable):
    """The caller has no such task; nothing was asked of the engine's queue."""


class A2ATaskEnded(A2ATaskNotCancelable):
    """The task had ended before; nothing was asked of the engine's queue."""


class A2AIdempotencyConflict(RuntimeError):
    """An idempotency key was replayed with a different logical request."""


class A2ADelegationUnavailable(RuntimeError):
    """The engine would not record the run's delegation; ``reason`` is a closed code.

    ``scopes`` names registered scopes that the run needed. The engine does not say which
    of them the user's role lacks, so a named scope may be one that the caller holds.
    """

    def __init__(self, reason: str, scopes: Iterable[str] = ()) -> None:
        super().__init__(reason)
        self.reason = reason
        self.scopes = tuple(sorted(scopes))

    def details(self) -> dict[str, Any]:
        """What the caller may read: the closed code, and the scopes that were needed."""
        named = {"required_scopes": list(self.scopes)} if self.scopes else {}
        return {"reason": self.reason, **named}


class A2ARunLimitReached(RuntimeError):
    """The caller started as many new runs as one day allows; a later try may succeed."""

    def __init__(self, limit: int, retry_after_s: int) -> None:
        super().__init__("RATE_LIMITED")
        self.limit = limit
        self.retry_after_s = retry_after_s

    def details(self) -> dict[str, int]:
        """What the caller may read: the limit of a day, and the seconds to wait."""
        return {"limit_per_day": self.limit, "retry_after_seconds": self.retry_after_s}


class A2ARunLimitNotEnforced(RuntimeError):
    """The message limits its run in ``field``, and this version would not hold the limit."""

    def __init__(self, field: str) -> None:
        super().__init__(
            f"{RUN_LIMIT_NOT_ENFORCED}: this version does not hold a run to {field}, "
            "so it starts no such run"
        )
        self.field = field

    def details(self) -> dict[str, str]:
        """What the caller may read: the closed code and the known name of the field."""
        return {"reason": RUN_LIMIT_NOT_ENFORCED, "field": self.field}
