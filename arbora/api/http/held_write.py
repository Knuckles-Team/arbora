"""A write that waits for a confirmation answers with its plan (ARBORA-OPS-R867.12).

The autonomy gate holds a write while the engine has no experience with such an action. An
HTTP client can not be asked, so the refusal carries the plan of exactly this call and says
how to send it back. Nothing has run then.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

from arbora.api.invoke.autonomy import HINT_PREVIEW

__all__ = ["NEXT_STEP", "PLAN_HEADER", "planned_call", "say_next_step", "with_plan"]

PLAN_HEADER = "Arbora-Plan-Ref"
NEXT_STEP = (
    "Nothing has run. To confirm, send the same request again with the header "
    f"{PLAN_HEADER} set to this plan_ref."
)
_HELD = "CONFIRMATION_REQUIRED"
_HINT_RESUBMIT = "resubmit_with_plan_ref"


def _details(outcome: Any, code: str) -> dict[str, Any] | None:
    """The details of ``outcome`` when it is the refusal ``code``."""
    if getattr(outcome, "code", None) != code:
        return None
    return dict(getattr(outcome, "details", None) or {})


def planned_call(asked: bool, plan_ref: str | None) -> bool:
    """Whether a request is a planned one: a plan that comes back is the wish to confirm it."""
    return asked or plan_ref is not None


async def with_plan(outcome: Any, preview: Callable[[], Awaitable[Any]]) -> Any:
    """``outcome``, with the plan of the call when the engine only holds it.

    Without a plan the refusal stays as it is: it says how to ask for one.
    """
    held = _details(outcome, _HELD)
    if held is None or held.get("hint") != HINT_PREVIEW:
        return outcome
    planned = await preview()
    plan = _details(planned, _HELD)
    if plan is None or "plan_ref" not in plan:
        return outcome
    return replace(planned, details={**held, **plan, "hint": _HINT_RESUBMIT})


def say_next_step(payload: dict[str, Any]) -> dict[str, Any]:
    """``payload``, and for a plan that waits for its confirmation how to send it back."""
    error = payload.get("error") or {}
    if error.get("code") == _HELD and "plan_ref" in (error.get("details") or {}):
        error["details"]["next_step"] = NEXT_STEP
    return payload
