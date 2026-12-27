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
from typing import Any, NamedTuple

from arbora.api.invoke.hidden_removals import engine_class

__all__ = [
    "CALLED_TOOL_OPERATION",
    "DIRECT_CALL_REQUIRED",
    "NOT_A_READER",
    "NOT_A_WRITER",
    "TOLD_REASONS",
    "action_class",
    "JointClass",
    "joint_of",
    "parent_class",
    "shown_class",
]

#: The one operation whose effect is the effect of the tool its arguments name.
CALLED_TOOL_OPERATION = "fleet.call"
#: Why a call to a server that holds secrets is refused; the pipeline passes it on.
DIRECT_CALL_REQUIRED = "direct_call_required"
#: Why a server with one login for everybody refuses a caller (ARBORA-IDENTITY-R047).
NOT_A_READER = "not_a_reader_of_this_server"
NOT_A_WRITER = "not_a_writer_of_this_server"
#: The reasons of the fleet that the caller of ``fleet.call`` reads; others go to the log.
TOLD_REASONS = frozenset({DIRECT_CALL_REQUIRED, NOT_A_READER, NOT_A_WRITER})
_PREFIX = f"{CALLED_TOOL_OPERATION}:"
#: The engine bound on one operation name and on one audit evidence value.
_MAX_BYTES = 256
_AUDIT_SEPARATORS = "|;"
#: Stands in the place of the server name when a pair is named by its digest.
_DIGEST = "sha256"


def action_class(op_id: str, params: Mapping[str, Any]) -> str:
    """``fleet.call:<server>:<tool>`` for a connector call, else the operation id.

    An engine method that may remove data or not is ``<operation>:removal`` when it does
    (ARBORA-OPS-R867.13).

    The form is unambiguous: a pair that would not fit, or that could read as another
    pair, is named ``fleet.call:sha256:<digest>`` over its canonical JSON array. A server
    called ``sha256`` is always named that way, so its tools never read as a digest.
    """
    if op_id != CALLED_TOOL_OPERATION:
        return engine_class(op_id, params)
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


class JointClass(NamedTuple):
    """An operation and the inner call that its approval covers; both rules gate it.

    A connector call that a caller makes directly has no outer operation.
    """

    outer: str
    inner: str
    #: Which of the two needs a rule of its own: the other one's does not stand for it.
    outer_alone: bool
    inner_alone: bool
    #: Without a rule of its own the called tool has the built-in one.
    inner_built_in: bool = False
    #: An agent run asks for the pair: without any rule it has the built-in one.
    asked: bool = False

    def key(self) -> str:
        """The pair as one JSON array: a name inside it is never read as two."""
        return json.dumps(
            {True: self, False: self[:-1]}[self.asked], ensure_ascii=False
        )


def joint_of(name: str) -> JointClass | None:
    """The pair that ``name`` is the key of; no single class begins with a bracket."""
    return JointClass(*json.loads(name)) if name.startswith("[") else None


def shown_class(name: str) -> str:
    """What a person reads for ``name``: the called tool, or both classes of a pair."""
    joint = joint_of(name)
    if joint is None:
        return name
    return " and ".join(part for part in joint[:2] if part)


def called_tool(name: str) -> tuple[str, str]:
    """The server and the tool that ``name`` names; both empty for any other class."""
    server, _, tool = name.removeprefix(_PREFIX).partition(":")
    named = name.startswith(_PREFIX) and server != _DIGEST
    return (server, tool) if named else ("", "")


def parent_class(name: str) -> str | None:
    """The class whose approval rule covers ``name`` when it has no rule of its own."""
    return CALLED_TOOL_OPERATION if name.startswith(_PREFIX) else None
