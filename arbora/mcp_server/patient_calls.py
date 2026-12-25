"""A call of a run that arbora refuses "for a moment" is sent again (ARBORA-A2A-R038.3).

After a start arbora reads each connector before it lets a call through. Such a refusal
says that nothing was sent and that the call may come again. The model gains nothing from
it, so the run waits and repeats the call itself. The time counts as waiting, not as work.
A stop of the run ends the pause at once.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from arbora.core.run_bounds import RunBounds
from arbora.core.run_end import RunEnd, RunEnded
from arbora.core.tool_work import only_waits
from arbora.fleet.gated_model import current_run

__all__ = ["require_ready", "settled"]

#: The pause where the refusal names none. It doubles with each try up to the longest.
_PAUSE_S = 1.0
_LONGEST_PAUSE_S = 5.0

#: The refusals of arbora after which the same call may come again: nothing was sent, or
#: it only reads.
_IN_A_MOMENT = frozenset(
    {
        "connector_is_being_read",
        "release_is_being_checked",
        "changed_while_it_was_checked",
        "changed_since_it_was_admitted",
        "connection_not_opened",
        "connection_took_too_long",
        "connector_at_its_limit",
        "read_not_repeated",
    }
)
#: The same for the start of an agent: it is not there yet, or it could not be checked.
_AGENT_IN_A_MOMENT = frozenset({"agent_being_set_up", "agent_check_unavailable"})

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


def _comes_again(
    asked: Mapping[str, Any],
    refusal: Mapping[str, Any],
    reasons: frozenset[str] = _IN_A_MOMENT | _AGENT_IN_A_MOMENT,
) -> bool:
    """Whether the run repeats the call; one with an approved plan is left to the model.

    The refusal can have used up the approval, and then a person has to be asked again.
    """
    return refusal.get("reason") in reasons and not asked.get("plan_ref")


def _again(asked: Mapping[str, Any], attempt: int) -> Mapping[str, Any]:
    """The arguments of the next try.

    A refusal can be kept under the key of its call, so the next one gets a key of its own.
    It is made from the first, so a call that comes again later finds the same results.
    """
    key = asked.get("idempotency_key")
    return {**asked, "idempotency_key": f"{key}:{attempt}"} if key else asked


def _pause(refusal: Mapping[str, Any], attempt: int) -> float:
    """What the refusal asks for at least, and longer with each try."""
    grown = min(_PAUSE_S * 2 ** (attempt - 1), _LONGEST_PAUSE_S)
    return max(float(refusal.get("retry_after_s") or 0), grown)


async def settled(call: Call, asked: Mapping[str, Any], bounds: RunBounds) -> Any:
    """The answer of ``call``, sent again while arbora only asks to come back.

    ``bounds`` say how often and how long.
    """
    payload, until = await call(asked), time.monotonic() + bounds.ready_seconds
    for attempt in range(1, bounds.ready_tries + 1):
        refusal = _refusal(payload)
        pause = _pause(refusal, attempt)
        if not _comes_again(asked, refusal) or time.monotonic() + pause > until:
            break
        async with only_waits():
            await asyncio.sleep(pause)
        payload = await call(_again(asked, attempt))
    return payload


def require_ready(asked: Mapping[str, Any], payload: Any) -> None:
    """End the run whose last try still met a connector that is being read.

    The model gains nothing from that answer. It is no refusal of the call, so the record
    of the run says that the connector was not ready. An agent that can not start yet ends
    nothing: the model reads the reason and can go on without it.
    """
    refusal, run = _refusal(payload), current_run()
    if run is None or not _comes_again(asked, refusal, _IN_A_MOMENT):
        return
    said = str(refusal.get("next_step") or refusal["reason"])
    raise run.end(RunEnded(RunEnd.CONNECTOR_NOT_READY, detail=said))
