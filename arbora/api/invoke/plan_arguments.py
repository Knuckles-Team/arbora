"""A plan is enough to send its call: arbora has the arguments (ARBORA-OPS-R867.22).

A run asks a person about one exact call. Later another run, or the person, sends it. The
one who sends may not know every argument, because arbora masks secret values wherever it
shows a call. So the arguments come from the plan, where they lie sealed. Everything after
this step judges the call as if it had come whole: the limits of the run, the rights, the
digest of the plan and the approval.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.api.invoke.action_class import CALLED_TOOL_OPERATION
from arbora.api.invoke.plan import SEALED_BY_ANOTHER
from arbora.security.operation_result import OpError

__all__ = ["with_planned_arguments"]


def _said(params: Mapping[str, Any]) -> dict[str, Any]:
    """What the request really says; an empty object says nothing."""
    return {name: value for name, value in params.items() if value not in ({}, None)}


def _agrees(said: Mapping[str, Any], planned: Mapping[str, Any]) -> bool:
    return all(planned.get(name) == value for name, value in said.items())


def _lost(op: Any, params: Mapping[str, Any], said: Mapping[str, Any]) -> Any:
    """The sealed arguments can not be read; a request that came whole needs none."""
    if op.id == CALLED_TOOL_OPERATION and "arguments" not in said:
        return OpError("PLAN_STALE", {"reason": SEALED_BY_ANOTHER})
    return params


async def with_planned_arguments(
    op: Any, params: Mapping[str, Any], caller: Any, plans: Any, plan_ref: str | None
) -> Any:
    """``params``, or the ones of the caller's own plan when these do not contradict it.

    Values that differ stay as they are, and the plan is refused as not matching.
    """
    read = getattr(plans, "own_arguments", None)
    if plan_ref is None or caller is None or read is None:
        return params
    kept = await read(plan_ref, caller, op.id)
    if kept is None:
        return params
    said = _said(params)
    if isinstance(kept, OpError):
        return _lost(op, params, said)
    return kept if _agrees(said, kept) else params
