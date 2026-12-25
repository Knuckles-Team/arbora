"""What an approval item asks a person to approve, in the words of one place (ARBORA-OPS-R918.51).

The page, the notice and the operations read an item here. Everything comes from the content
that the process recorded when it filed the item, where secret values are already masked.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any, Literal

from pydantic import Field

from arbora.access.masked_rows import in_plain_signs
from arbora.access.shown_arguments import LEFT_OUT
from arbora.api.ops._common import Params

__all__ = [
    "ApprovalCall",
    "AskedBy",
    "call_of",
    "circumstances",
]

_FLEET_CALL = "fleet.call"
_ARGUMENTS = "arguments."
_NOT_ALL = "Not all arguments are shown."
_SHORTENED = "The arguments are longer than what is shown here."
_WHY: Mapping[str, str] = MappingProxyType(
    {
        "engine": "An approval rule asks a person to decide about this.",
        "builtin": "This connector tool can destroy something, administers, changes "
        "rights or money, or does not say what it does, and no approval rule covers it.",
    }
)
_WHY_ACTION = "The action rules ask a person to decide about this."
_WHY_STEP = "This step of a process waits for a person."


class ApprovalCall(Params):
    """Exactly what runs after the approval, with secret values masked."""

    kind: Literal["operation", "connector_tool", "action", "process_step"]
    #: Where it acts: the connector's server, the target of an action, or ``arbora``.
    target: str
    #: The tool, the operation, the action or the step.
    name: str
    #: The path of each argument and its value as a person may read it.
    arguments: dict[str, Any] = Field(default_factory=dict)
    #: What the person has to know about the values, for example that some are masked.
    note: str | None = None


class AskedBy(Params):
    """Who asked, from the verified session and never from the request."""

    id: str
    kind: str
    #: The client, or that it was an agent run.
    over: str


def _all_said(call: ApprovalCall) -> ApprovalCall:
    """``call`` with a sentence when the item lists only a part of the arguments."""
    if LEFT_OUT not in call.arguments:
        return call
    said = " ".join(filter(None, (call.note, _NOT_ALL)))
    return call.model_copy(update={"note": said})


def _object(text: Any) -> dict[str, Any]:
    """``text`` as a JSON object; anything else is shown as the text it is."""
    if not text:
        return {}
    try:
        read = json.loads(str(text))
    except ValueError:
        read = text
    return read if isinstance(read, dict) else {"text": str(text)}


def _tool_call(grant: Mapping[str, Any]) -> ApprovalCall:
    rows = _object(grant.get("arguments"))
    note = rows.pop("note", None)
    server, tool = rows.pop("server", None), rows.pop("tool", None)
    named = {name.removeprefix(_ARGUMENTS): value for name, value in rows.items()}
    return ApprovalCall(
        kind="connector_tool",
        target=str(server),
        name=str(tool),
        arguments=named,
        note=note,
    )


def _operation(grant: Mapping[str, Any]) -> ApprovalCall:
    return ApprovalCall(
        kind="operation",
        target="arbora",
        name=str(grant.get("op_id")),
        arguments=_object(grant.get("arguments")),
    )


def _action(grant: Mapping[str, Any]) -> ApprovalCall:
    return ApprovalCall(
        kind="action",
        target=str(grant.get("target")),
        name=str(grant.get("kind")),
        arguments=_object(grant.get("params_json")),
        note=_SHORTENED if grant.get("params_shortened") else None,
    )


def _step(grant: Mapping[str, Any]) -> ApprovalCall:
    return ApprovalCall(
        kind="process_step",
        target=str(grant.get("run_id")),
        name=str(grant.get("step_id")),
    )


def _form(
    grant: Mapping[str, Any],
) -> tuple[Callable[[Mapping[str, Any]], ApprovalCall], str]:
    """How ``grant`` is read, and why it waits."""
    if "params_json" in grant:
        return _action, _WHY_ACTION
    if "step_id" in grant:
        return _step, _WHY_STEP
    read = _tool_call if grant.get("op_id") == _FLEET_CALL else _operation
    return read, _WHY.get(str(grant.get("gate_source")), _WHY["engine"])


def _in_plain_signs(value: Any) -> Any:
    """The same values, without a sign that nobody sees in a name or a text."""
    if isinstance(value, str):
        return in_plain_signs(value)
    if isinstance(value, Mapping):
        return {in_plain_signs(str(k)): _in_plain_signs(v) for k, v in value.items()}
    return [_in_plain_signs(v) for v in value] if isinstance(value, list) else value


def call_of(grant: Mapping[str, Any]) -> ApprovalCall:
    """What ``grant`` asks a person to approve."""
    read, _ = _form(grant)
    call = _all_said(read(grant))
    return call.model_copy(
        update={
            "target": in_plain_signs(call.target),
            "name": in_plain_signs(call.name),
            "arguments": _in_plain_signs(call.arguments),
        }
    )


def circumstances(lease: Mapping[str, Any]) -> dict[str, Any]:
    """Who asked, when, why arbora asks a person, and how many people have to agree."""
    grant = lease.get("grant") or {}
    asked = AskedBy(
        id=str(grant.get("proposer") or ""),
        kind=str(grant.get("proposer_kind") or "unknown"),
        over=str(grant.get("asked_over") or ""),
    )
    return {
        "asked_by": asked.model_dump(),
        "asked_at_ms": lease.get("issued_at_ms"),
        "why_asked": _form(grant)[1],
        "approvers_needed": 1 + (grant.get("gate_two_person") is True),
    }
