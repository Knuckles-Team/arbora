"""What an approval proof is made of, shared by its route, its scope and its keeper.

The proofs themselves live in ``arbora.fleet.approval_proof`` (ARBORA-FLEET-R103).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["ApprovedPlan", "ProofRefused", "RedeemRequest", "Redeemed"]


class ProofRefused(Exception):
    """No proof was issued or redeemed; ``code`` is the served refusal."""

    def __init__(self, code: str, reason: str) -> None:
        super().__init__(code)
        self.code = code
        #: For the log of arbora only. The connector always gets the same refusal.
        self.reason = reason


async def _nothing_is_left() -> bool:
    return False


@dataclass(frozen=True, slots=True)
class ApprovedPlan:
    """The consumed plan of the running call."""

    plan_ref: str
    approval_id: str
    tenant: str
    #: Who started the call, also when a service credential carries it.
    caller: str
    #: The plan binding, handed to the approval check unchanged.
    binding: Any
    #: The class whose approval rule gated the plan, when it is not the operation itself.
    action_class: str = ""
    #: The person at the machine of an installation without sign-in asked for the call,
    #: not somebody on the network, and not a run.
    by_local_person: bool = False
    #: The verified session of the caller. An approval that arbora gave in a person's
    #: place counts only in a session of that person, also when the call leaves.
    session: Any = field(default=None, repr=False)
    #: Whether arbora may still approve this call in a person's place, asked anew. Nobody
    #: looked at such a call, so what it rests on is judged again before it leaves.
    left_to_arbora: Callable[[], Awaitable[bool]] = _nothing_is_left


class RedeemRequest(BaseModel):
    """What a connector sends to redeem a proof."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    approval_id: str = Field(min_length=1, max_length=128)
    tenant: str = Field(min_length=1, max_length=256)
    connector: str = Field(min_length=1, max_length=128)
    tool: str = Field(min_length=1, max_length=256)
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    caller: str = Field(min_length=1, max_length=512)
    expires_at: str = Field(min_length=1, max_length=64)
    evidence: str = Field(min_length=32, max_length=256)
    redemption_id: str = Field(min_length=1, max_length=128)


@dataclass(frozen=True, slots=True)
class Redeemed:
    """The answer to a connector; every field but the ids comes from the approval."""

    approval_id: str
    redemption_id: str
    approver: str
    person: str
    #: The approver is the person who started the call.
    own_approval: bool
    sole_approver_in_person: bool
    #: Arbora approved in the person's place; nobody looked at the call.
    standing_approval: bool
    verdict: str = "approved"

    def as_result(self) -> dict[str, Any]:
        return asdict(self)
