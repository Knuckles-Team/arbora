"""The refusal of an approval (ARBORA-OPS-R918.15)."""

from __future__ import annotations

__all__ = ["ApprovalRefusal"]

_AGAIN = "ask again: request the operation without a plan_ref and approve the new item"


class ApprovalRefusal(Exception):
    """Why an approval does not count, and what to do about it."""

    def __init__(self, code: str, reason: str, next_step: str = _AGAIN) -> None:
        super().__init__(f"{code}: {reason}")
        self.code, self.reason, self.next_step = code, reason, next_step

    def details(self) -> dict[str, str]:
        return {"reason": self.reason, "next_step": self.next_step}
