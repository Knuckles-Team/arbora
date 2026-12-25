"""A call of a run that arbora refuses "for a moment" is sent again (ARBORA-A2A-R038.3).

After a start arbora reads each connector before it lets a call through. Such a refusal
says that nothing was sent and that the call may come again. The model gains nothing from
it, so the run waits and repeats the call itself. The time counts as waiting, not as work.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from arbora.core.tool_work import only_waits

__all__ = ["MOST_SECONDS", "MOST_TRIES", "settled"]

#: How often one call is sent again, and for how long, before the model gets the refusal.
MOST_TRIES = 20
MOST_SECONDS = 60.0
#: The pause where the refusal names none.
_PAUSE_S = 1.0

#: The refusals of arbora after which nothing was sent and the same call may come again.
_IN_A_MOMENT = frozenset(
    {
        "connector_is_being_read",
        "release_is_being_checked",
        "changed_while_it_was_checked",
    }
)

Call = Callable[[Mapping[str, Any]], Awaitable[Any]]


def _refusal(payload: Any) -> Mapping[str, Any]:
    """The details of a refusal by arbora itself; empty for any other answer.

    A connector can answer with the same words. It is not believed: only arbora knows
    whether something was sent.
    """
    error = payload.get("error") if isinstance(payload, Mapping) else None
    if not isinstance(error, Mapping) or error.get("source") != "arbora":
        return {}
    details = error.get("details")
    return details if isinstance(details, Mapping) else {}


def _comes_again(asked: Mapping[str, Any], refusal: Mapping[str, Any]) -> bool:
    """Whether the run repeats the call; one with an approved plan is left to the model.

    The refusal can have used up the approval, and then a person has to be asked again.
    """
    return refusal.get("reason") in _IN_A_MOMENT and not asked.get("plan_ref")


def _again(asked: Mapping[str, Any], attempt: int) -> Mapping[str, Any]:
    """The arguments of the next try.

    A refusal can be kept under the key of its call, so the next one gets a key of its own.
    It is made from the first, so a call that comes again later finds the same results.
    """
    key = asked.get("idempotency_key")
    return {**asked, "idempotency_key": f"{key}:{attempt}"} if key else asked


async def settled(call: Call, asked: Mapping[str, Any]) -> Any:
    """The answer of ``call``, sent again while arbora only asks to come back."""
    payload, until = await call(asked), time.monotonic() + MOST_SECONDS
    for attempt in range(1, MOST_TRIES + 1):
        refusal = _refusal(payload)
        pause = float(refusal.get("retry_after_s") or _PAUSE_S)
        if not _comes_again(asked, refusal) or time.monotonic() + pause > until:
            break
        async with only_waits():
            await asyncio.sleep(pause)
        payload = await call(_again(asked, attempt))
    return payload
