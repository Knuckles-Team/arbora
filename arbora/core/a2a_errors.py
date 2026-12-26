"""Errors of the A2A task authority that more than one unit raises or reads."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from .run_limit_fields import RUN_LIMIT_NOT_ENFORCED

__all__ = [
    "A2ADelegationUnavailable",
    "A2ADenied",
    "A2AIdempotencyConflict",
    "A2AInvalid",
    "A2ARefusal",
    "A2ARunLimitNotEnforced",
    "A2ARunLimitReached",
    "A2ATaskEnded",
    "A2ATaskIdInvalid",
    "A2ATaskNotCancelable",
    "A2ATaskUnknown",
]


class A2ARefusal(RuntimeError):
    """A task was refused; ``code`` is the closed code that every door answers."""

    code = "UNAVAILABLE"

    def details(self) -> dict[str, Any]:
        """What the caller may read beside the code; never caller input."""
        return {}


class A2AInvalid(A2ARefusal, ValueError):
    """A part of the request that arbora does not take; ``reason`` is a closed code."""

    code = "INVALID_ARGUMENT"

    def __init__(self, reason: str, *, field: str = "message") -> None:
        super().__init__(reason)
        self.reason = reason
        self.field = field

    def details(self) -> dict[str, Any]:
        return {"field": self.field, "reason": self.reason}


class A2ADenied(A2ARefusal, PermissionError):
    """The caller may not do this; ``reason`` is a closed code."""

    code = "POLICY_DENIED"

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason

    def details(self) -> dict[str, Any]:
        return {"reason": self.reason}


class A2ATaskIdInvalid(A2AInvalid):
    """The text is no id of an A2A task, so no task can have it."""

    def __init__(self) -> None:
        super().__init__("task_id_invalid", field="task_id")


class A2ATaskNotCancelable(RuntimeError):
    """A task is unknown, terminal, or held by a non-cancelable authority."""


class A2ATaskUnknown(A2ATaskNotCancelable):
    """The caller has no such task; nothing was asked of the engine's queue."""


class A2ATaskEnded(A2ATaskNotCancelable):
    """The task had ended before; nothing was asked of the engine's queue."""


class A2AIdempotencyConflict(A2ARefusal):
    """An idempotency key was replayed with a different logical request."""

    code = "IDEMPOTENCY_CONFLICT"


#: A refusal that names scopes is about a right that is missing.
_MISSING_SCOPES = ("POLICY_DENIED", "SCOPE_REQUIRED")


class A2ADelegationUnavailable(A2ARefusal):
    """The engine would not record the run's delegation; ``reason`` is a closed code.

    ``scopes`` names registered scopes that the run needed. The engine does not say which
    of them the user's role lacks, so a named scope may be one that the caller holds.
    """

    code = "POLICY_DENIED"

    def __init__(self, reason: str, scopes: Iterable[str] = ()) -> None:
        super().__init__(reason)
        self.reason = reason
        self.scopes = tuple(sorted(scopes))
        self.code = _MISSING_SCOPES[bool(self.scopes)]

    def details(self) -> dict[str, Any]:
        """What the caller may read: the closed code, and the scopes that were needed."""
        named = {"missing_scopes": list(self.scopes)} if self.scopes else {}
        return {"reason": self.reason.lower(), **named}


class A2ARunLimitReached(A2ARefusal):
    """The caller started as many new runs as one day allows; a later try may succeed."""

    code = "RATE_LIMITED"

    def __init__(self, limit: int, retry_after_s: int) -> None:
        super().__init__("RATE_LIMITED")
        self.limit = limit
        self.retry_after_s = retry_after_s

    def details(self) -> dict[str, Any]:
        """What the caller may read: the limit of a day, and the seconds to wait."""
        return {"limit_per_day": self.limit, "retry_after_s": self.retry_after_s}


class A2ARunLimitNotEnforced(A2ARefusal):
    """The message limits its run in ``field``, and this version would not hold the limit."""

    code = RUN_LIMIT_NOT_ENFORCED

    def __init__(self, field: str) -> None:
        super().__init__(
            f"{RUN_LIMIT_NOT_ENFORCED}: this version does not hold a run to {field}, "
            "so it starts no such run"
        )
        self.field = field

    def details(self) -> dict[str, Any]:
        """What the caller may read: the closed code and the known name of the field."""
        return {"reason": RUN_LIMIT_NOT_ENFORCED, "field": self.field}
