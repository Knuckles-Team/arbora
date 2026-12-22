"""Errors of the A2A task authority that more than one unit raises or reads."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

__all__ = ["A2ADelegationUnavailable", "A2AIdempotencyConflict"]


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
