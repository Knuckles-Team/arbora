"""Errors of the A2A task authority that more than one unit raises or reads."""

from __future__ import annotations

__all__ = ["A2ADelegationUnavailable", "A2AIdempotencyConflict"]


class A2AIdempotencyConflict(RuntimeError):
    """An idempotency key was replayed with a different logical request."""


class A2ADelegationUnavailable(RuntimeError):
    """The engine would not record the run's delegation; ``reason`` is a closed code."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason
