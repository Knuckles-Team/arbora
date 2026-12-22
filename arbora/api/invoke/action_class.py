"""The action class one call is judged as (ARBORA-OPS-R867.4).

An operation is its own action class. ``fleet.call`` is the exception: what it does is
what the called tool does, so its class names the server and the tool. The autonomy
question, the approval rule, the plan and the audit entry all use this one class, so trust
or a rule for one tool never covers another tool.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

__all__ = [
    "CALLED_TOOL_OPERATION",
    "action_class",
    "judged_together",
    "parent_class",
    "with_inner_class",
]

#: The one operation whose effect is the effect of the tool its arguments name.
CALLED_TOOL_OPERATION = "fleet.call"
_PREFIX = f"{CALLED_TOOL_OPERATION}:"
#: The engine bound on one operation name and on one audit evidence value.
_MAX_BYTES = 256
_AUDIT_SEPARATORS = "|;"
#: Joins an operation with the inner call that its approval covers.
_WITH = " with "
#: Stands in the place of the server name when a pair is named by its digest.
_DIGEST = "sha256"


def action_class(op_id: str, params: Mapping[str, Any]) -> str:
    """``fleet.call:<server>:<tool>`` for a connector call, else the operation id.

    The form is unambiguous: a pair that would not fit, or that could read as another
    pair, is named ``fleet.call:sha256:<digest>`` over its canonical JSON array. A server
    called ``sha256`` is always named that way, so its tools never read as a digest.
    """
    if op_id != CALLED_TOOL_OPERATION:
        return op_id
    server, tool = str(params.get("server", "")), str(params.get("tool", ""))
    name = f"{_PREFIX}{server}:{tool}"
    if server not in ("", _DIGEST) and ":" not in server and _fits(name):
        return name
    pair = json.dumps([server, tool], ensure_ascii=False, separators=(",", ":"))
    digest = hashlib.sha256(pair.encode("utf-8", "surrogatepass")).hexdigest()
    return f"{_PREFIX}{_DIGEST}:{digest}"


def _fits(name: str) -> bool:
    return (
        name.isprintable()
        and len(name.encode()) <= _MAX_BYTES
        and not any(char in name for char in _AUDIT_SEPARATORS)
    )


def with_inner_class(outer: str, inner: str) -> str:
    """The class of a plan that also covers one inner call; both rules gate it.

    ``inner`` is empty for a plan that covers none.
    """
    return f"{outer}{_WITH}{inner}" if inner else outer


def judged_together(name: str) -> tuple[str, ...]:
    """The classes whose rules gate ``name``; an operation id never holds the separator."""
    return tuple(name.split(_WITH, 1))


def parent_class(name: str) -> str | None:
    """The class whose approval rule covers ``name`` when it has no rule of its own."""
    return CALLED_TOOL_OPERATION if name.startswith(_PREFIX) else None
