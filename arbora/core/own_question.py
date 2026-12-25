"""A question that arbora's own process may not ask the engine (ARBORA-OPS-R036.2)."""

from __future__ import annotations

__all__ = ["OwnQuestionRefused"]


class OwnQuestionRefused(PermissionError):
    """Arbora stopped its own question, because the list of the process lacks it.

    Only a fault in arbora can cause this, and another try never helps. ``asked`` names
    the method and its operation.
    """

    def __init__(self, asked: str) -> None:
        super().__init__(f"the process does not send {asked}")
        self.asked = asked
