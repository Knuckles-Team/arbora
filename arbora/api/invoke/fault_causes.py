"""What a fault of a dispatch consists of, for the log and for a typed refusal."""

from __future__ import annotations


def leaves_of(exc: BaseException) -> list[BaseException]:
    """The faults inside a task group, or the fault itself."""
    if isinstance(exc, BaseExceptionGroup):
        return [leaf for sub in exc.exceptions for leaf in leaves_of(sub)]
    return [exc]


def cause_classes(exc: BaseException) -> str:
    """Leaf exception classes only: a task-group wrapper hides its cause in str()."""
    return ",".join(dict.fromkeys(type(leaf).__name__ for leaf in leaves_of(exc)))
