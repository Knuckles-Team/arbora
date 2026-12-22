"""What ``arbora tools`` does with a call that waits (ARBORA-OPS-R867.12).

At a terminal the person sees what the call does and answers yes or no. Without one the
command ends with the reference of the plan and the way to confirm it. It never confirms
by itself.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Awaitable, Callable, Mapping
from types import MappingProxyType
from typing import Any

from arbora.client.http import OperationError

__all__ = ["PLAN_HEADER", "answered"]

PLAN_HEADER = "arbora-plan-ref"
#: Sends the call with further headers.
Send = Callable[[Mapping[str, str]], Awaitable[Mapping[str, Any]]]
_YES = frozenset({"y", "yes"})
_WHAT: Mapping[str, str] = MappingProxyType(
    {
        "write": "changes something",
        "destructive": "can not be undone, or does not say whether it can",
    }
)


def _details(error: OperationError) -> Mapping[str, Any]:
    inner = error.details.get("details")
    return inner if isinstance(inner, Mapping) else error.details


def _plan_of(error: OperationError) -> str | None:
    """The plan that waits for this caller's yes."""
    reference = _details(error).get("plan_ref")
    held = error.code == "CONFIRMATION_REQUIRED" and isinstance(reference, str)
    return str(reference) if held else None


def _ask(question: str) -> str:
    """The answer of the person at the terminal; empty without one."""
    if not (sys.stdin.isatty() and sys.stderr.isatty()):
        return ""
    print(question, end="", file=sys.stderr, flush=True)
    return sys.stdin.readline()


def _shown(value: Any) -> str:
    """One line in which no control or direction character reaches the terminal."""
    return json.dumps(value, ensure_ascii=True, sort_keys=True)


def _agreed(path: str, arguments: Mapping[str, Any], held: OperationError) -> bool:
    """Whether the person says yes to exactly this call."""
    effect = str(_details(held).get("effect"))
    answer = _ask(
        f"Tool: {_shown(path)}\n"
        f"Arguments: {_shown(dict(arguments))}\n"
        f"This call {_WHAT.get(effect, 'needs your confirmation')}. Nothing has run yet.\n"
        "Run it? [y/N] "
    )
    return answer.strip().lower() in _YES


def _say_how(plan: str, refused: OperationError) -> None:
    """Say that nothing ran and how the same call goes on."""
    waits = refused.code == "APPROVAL_REQUIRED"
    then = "After an approver has agreed, run" if waits else "To confirm, run"
    print(
        f"Nothing has run. {then} the same tool with the same arguments:\n"
        f"  arbora tools run <path> --json '<arguments>' --plan {plan}",
        file=sys.stderr,
    )


async def _confirm(send: Send, plan: str) -> Mapping[str, Any]:
    try:
        return await send({PLAN_HEADER: plan})
    except OperationError as refused:
        if refused.code == "APPROVAL_REQUIRED":
            _say_how(plan, refused)
        raise


async def answered(
    send: Send, path: str, arguments: Mapping[str, Any], *, plan: str | None
) -> Mapping[str, Any]:
    """The answer of one call; a call that waits runs only after a yes to it.

    ``plan`` is the reference that an earlier run of the same call printed.
    """
    if plan:
        return await _confirm(send, plan)
    try:
        return await send({})
    except OperationError as held:
        waiting = _plan_of(held)
        if waiting is None:
            raise
        if not _agreed(path, arguments, held):
            _say_how(waiting, held)
            raise
    return await _confirm(send, waiting)
