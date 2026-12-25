"""One attempt at a call that a person approved (ARBORA-OPS-R009.18).

An approval is used once. The engine decides which attempt uses it, by comparing the
revision that the attempt read. It answers a repeated key with the first answer again, so
each attempt has a key of its own. An attempt also has an end: after it, the attempt can
neither use the plan nor send the call, and another one may take the entry over.
"""

from __future__ import annotations

import asyncio
import secrets
from collections.abc import Awaitable
from typing import TYPE_CHECKING, Any, Final

from arbora.security.operation_result import OpError

if TYPE_CHECKING:
    from arbora.api.invoke.audit import EffectReservation

__all__ = [
    "ATTEMPT_MS",
    "USED_MEANWHILE",
    "USE_S",
    "by_another_attempt",
    "key_of_attempt",
    "lost_plan",
    "used_in_time",
]

#: After this time another process may take the entry of an attempt over.
ATTEMPT_MS: Final = 60_000
#: An attempt uses its plan within this time, or never. The rest is for unequal clocks.
USE_S: Final = 45.0
#: The reason of a refusal when the engine gave the plan to another attempt.
USED_MEANWHILE: Final = "used_by_another_attempt"
_TOO_LATE: Final = "the plan was not used in time"


def key_of_attempt(what: str, subject: str) -> str:
    """A key that no other attempt has, so the engine compares and repeats no answer."""
    return f"{what}:{subject}:{secrets.token_hex(16)}"


def lost_plan(lease: Any) -> OpError:
    """Why the engine did not let an attempt use a plan that it had read as unused."""
    status = lease.get("status") if isinstance(lease, dict) else None
    if status in {"active", "expired"}:  # nobody used it: its time is over
        return OpError("PLAN_EXPIRED")
    return OpError("PLAN_CONSUMED", {"reason": USED_MEANWHILE})


def by_another_attempt(refused: Any, reservation: EffectReservation | None) -> Any:
    """Of two attempts at one entry the other one used the plan, and may have sent."""
    again = reservation is not None and reservation.again
    lost = refused.details.get("reason") == USED_MEANWHILE
    if refused.code == "PLAN_CONSUMED" and (again or lost):
        return OpError("INDETERMINATE")
    return refused


async def used_in_time(
    use: Awaitable[Any], reservation: EffectReservation | None
) -> Any:
    """The answer of ``use``, which ends with the time of the attempt.

    An answer that comes later sends nothing, also when it says that the plan is used.
    """
    use_by = None if reservation is None else reservation.use_by
    if use_by is None:
        return await use
    try:
        async with asyncio.timeout_at(use_by):
            refused = await use
    except TimeoutError:
        return OpError("UNAVAILABLE", {"reason": _TOO_LATE})
    late = asyncio.get_running_loop().time() >= use_by
    return OpError("INDETERMINATE") if refused is None and late else refused
