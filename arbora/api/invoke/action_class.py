"""The action class one call is judged as (ARBORA-OPS-R867.4).

An operation is its own action class. ``fleet.call`` is the exception: what it does is
what the called tool does, so its class names the server and the tool. The autonomy
question, the approval rule, the plan and the audit entry all use this one class, so trust
or a rule for one tool never covers another tool.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from typing import Any

__all__ = ["CALLED_TOOL_OPERATION", "action_class", "parent_class"]

#: The one operation whose effect is the effect of the tool its arguments name.
CALLED_TOOL_OPERATION = "fleet.call"
_PREFIX = f"{CALLED_TOOL_OPERATION}:"
#: The engine bound on one operation name and on one audit evidence value.
_MAX_BYTES = 256
_AUDIT_SEPARATORS = "|;"


def action_class(op_id: str, params: Mapping[str, Any]) -> str:
    """``fleet.call:<server>:<tool>`` for a connector call, else the operation id.

    The form is unambiguous: a pair that would not fit, or that could read as another
    pair, is named by its digest behind an empty server name, which no server has.
    """
    if op_id != CALLED_TOOL_OPERATION:
        return op_id
    server, tool = str(params.get("server", "")), str(params.get("tool", ""))
    name = f"{_PREFIX}{server}:{tool}"
    if server and ":" not in server and _fits(name):
        return name
    pair = f"{len(server)}:{server}{tool}".encode()
    return f"{_PREFIX}:{hashlib.sha256(pair).hexdigest()}"


def _fits(name: str) -> bool:
    return (
        len(name.encode()) <= _MAX_BYTES
        and name.isprintable()
        and not any(char in name for char in _AUDIT_SEPARATORS)
    )


def parent_class(name: str) -> str | None:
    """The class whose approval rule covers ``name`` when it has no rule of its own."""
    return CALLED_TOOL_OPERATION if name.startswith(_PREFIX) else None
