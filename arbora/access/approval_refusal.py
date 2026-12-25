"""The refusal of an approval (ARBORA-OPS-R918.15)."""

from __future__ import annotations

__all__ = ["ApprovalRefusal"]

_AGAIN = "ask again: request the operation without a plan_ref and approve the new item"

_SIGN_IN = "open console_url and sign in again to approve this one request"


class ApprovalRefusal(Exception):
    """Why an approval does not count, and what to do about it."""

    def __init__(self, code: str, reason: str, next_step: str = _AGAIN) -> None:
        super().__init__(f"{code}: {reason}")
        self.code, self.reason, self.next_step = code, reason, next_step
        #: The page on which a sign-in lets the person go on (ARBORA-OPS-R918.12.3).
        self.page: dict[str, str] = {}

    def details(self) -> dict[str, str]:
        return {"reason": self.reason, "next_step": self.next_step, **self.page}

    def at_page(self, address: str) -> ApprovalRefusal:
        """The same refusal with the page that takes the person further."""
        found = ApprovalRefusal(self.code, self.reason, _SIGN_IN)
        found.page = {"console_url": address}
        return found
