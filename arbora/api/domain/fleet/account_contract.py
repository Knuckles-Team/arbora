"""What the page that connects an account and the fleet that holds it say to each other.

The page is an operation and the accounts belong to the fleet, so both know only this
module (ARBORA-IDENTITY-R059.2).
"""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["CONNECTED_ACCOUNTS", "AccountRefused", "Answer"]

#: The name under which the composition root binds the accounts.
CONNECTED_ACCOUNTS = "connected_accounts"


class AccountRefused(RuntimeError):
    """Nothing was connected; the sentence is for the person and quotes no provider."""

    def __init__(self, status: int, code: str, sentence: str) -> None:
        super().__init__(code)
        self.status, self.code, self.sentence = status, code, sentence


@dataclass(frozen=True, slots=True)
class Answer:
    """What the provider sent back through the person's browser."""

    state: str
    code: str = ""
    #: ``None`` when the provider did not name itself.
    issuer: str | None = None

    def __repr__(self) -> str:
        return "Answer(...)"
