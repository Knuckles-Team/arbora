"""Errors of the A2A task authority that more than one unit raises or reads."""

from __future__ import annotations

__all__ = ["A2AIdempotencyConflict"]


class A2AIdempotencyConflict(RuntimeError):
    """An idempotency key was replayed with a different logical request."""


class A2AForkRefused(Exception):
    """A conversation fork was refused with a typed code (ARBORA-A2A-R001.3.2)."""

    def __init__(self, code: str, details: dict[str, object] | None = None) -> None:
        self.code = code
        self.details = details or {}
        super().__init__(code)
