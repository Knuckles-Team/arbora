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

from arbora.api.domain.fleet.call_class import told_why
from arbora.api.ops._common import Params

__all__ = ["ApprovalCall", "AskedBy", "call_of", "circumstances"]

_FLEET_CALL = "fleet.call"
_ARGUMENTS = "arguments."
_NOT_ALL = "Not all arguments are shown."
#: The name under which an item says how many arguments it leaves out.
_LEFT_OUT = "..."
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
    #: The work item of the run that asked, when an agent did.
    run_item: str | None = None
    #: The agent, its step, and the run whose graph the step belongs to.
    agent: str | None = None
    step: str | None = None
    above_run: str | None = None


def _all_said(call: ApprovalCall) -> ApprovalCall:
    """``call`` with a sentence when the item lists only a part of the arguments."""
    if _LEFT_OUT not in call.arguments:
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
    return read, _told(grant)


def _told(grant: Mapping[str, Any]) -> str:
    """Which reasons hold for this very call, when no approval rule asks (R918.73)."""
    source = str(grant.get("gate_source"))
    general = _WHY.get(source, _WHY["engine"])
    if source != "builtin":
        return general
    return told_why(str(grant.get("asked_because") or "")) or general


def call_of(grant: Mapping[str, Any]) -> ApprovalCall:
    """What ``grant`` asks a person to approve."""
    read, _ = _form(grant)
    return _all_said(read(grant))


def _asked_by(grant: Mapping[str, Any]) -> AskedBy:
    who = _object(grant.get("asked_as"))
    return AskedBy(
        id=str(grant.get("proposer") or ""),
        kind=str(grant.get("proposer_kind") or "unknown"),
        over=str(grant.get("asked_over") or ""),
        run_item=str(grant.get("asked_by_run") or "") or None,
        agent=who.get("agent"),
        step=who.get("step"),
        above_run=who.get("above"),
    )


def circumstances(lease: Mapping[str, Any]) -> dict[str, Any]:
    """Who asked, when, why arbora asks a person, and how many people have to agree."""
    grant = lease.get("grant") or {}
    return {
        "asked_by": _asked_by(grant).model_dump(),
        "asked_at_ms": lease.get("issued_at_ms"),
        "why_asked": _form(grant)[1],
        "approvers_needed": 1 + (grant.get("gate_two_person") is True),
    }
