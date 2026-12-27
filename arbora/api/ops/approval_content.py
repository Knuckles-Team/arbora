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
from arbora.access.payment_fields import Found, PaymentFields, fields_of
from arbora.access.payment_words import mixed_letters, says_what_is_paid
from arbora.access.shown_arguments import LEFT_OUT, in_shown_signs
from arbora.api.domain.fleet.call_class import told_why
from arbora.api.invoke.inner_calls import is_payment
from arbora.api.ops._common import Params
from arbora.security.run_tool_subset import AFTER_SECRETS

__all__ = [
    "ApprovalCall",
    "AskedBy",
    "call_of",
    "circumstances",
]

_FLEET_CALL = "fleet.call"
_ARGUMENTS = "arguments."
_NO_ARGUMENTS = "arguments"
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


class PaymentValue(Params):
    """One value of a payment. It is the caller's text: show it in quotes, as text."""

    #: The path of the argument, also below a JSON text.
    argument: str
    value: Any


class Payment(Params):
    """What the request names, each value beside its argument (ARBORA-OPS-R918.12.4).

    Several values of one field all stand here; arbora chooses none of them. A field that
    the request does not name is empty.
    """

    amount: list[PaymentValue]
    currency: list[PaymentValue]
    recipient: list[PaymentValue]
    paid_from: list[PaymentValue]
    #: Arguments that are called an amount and that arbora could not read as a number.
    no_number: list[str]
    #: Arguments with a text that holds more values, which arbora did not read.
    not_read: list[str]
    #: Every argument that stands in no list above. Arbora goes by the names, so an amount
    #: or a recipient can be among them: a surface shows how many there are.
    not_assigned: list[str]


class ApprovalCall(Params):
    """Exactly what runs after the approval, with secret values masked."""

    kind: Literal["operation", "connector_tool", "action", "process_step"]
    #: Where it acts: the connector's server, the target of an action, or ``arbora``.
    target: str
    #: The tool, the operation, the action or the step.
    name: str
    #: The path of each argument and its value as a person may read it.
    arguments: dict[str, Any] = Field(default_factory=dict)
    #: The arguments that say who gets what. A surface that folds a long text never folds
    #: one of these (ARBORA-OPS-R918.12.4).
    always_open: list[str] = Field(default_factory=list)
    payment: Payment | None = None
    #: What the person has to know about the values, for example that some are masked.
    #: Of a payment it says first how many values each field has and what is not named.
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


def _drop_the_row_of_an_empty_call(rows: dict[str, Any]) -> None:
    """Without its prefix the name stands for a call that has no arguments at all.

    A row that says anything stays, so nobody reads that the call has none.
    """
    if rows.get(_NO_ARGUMENTS) in ({}, None, ""):
        rows.pop(_NO_ARGUMENTS, None)


def _tool_call(grant: Mapping[str, Any]) -> ApprovalCall:
    rows = _object(grant.get("arguments"))
    note = rows.pop("note", None)
    server, tool = rows.pop("server", None), rows.pop("tool", None)
    _drop_the_row_of_an_empty_call(rows)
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


def _in_plain_signs(value: Any, name: str = "") -> Any:
    """The same values, without a sign that nobody sees in a name or a text."""
    if isinstance(value, Mapping):
        return {
            in_plain_signs(str(k)): _in_plain_signs(v, str(k)) for k, v in value.items()
        }
    if isinstance(value, list):
        return [_in_plain_signs(v, name) for v in value]
    return in_shown_signs(name, value)


def _pays(grant: Mapping[str, Any], call: ApprovalCall) -> bool:
    return call.kind in ("connector_tool", "operation") and is_payment(grant)


def _listed(found: list[Found]) -> list[PaymentValue]:
    return [PaymentValue(argument=one.path, value=one.value) for one in found]


def _paths(found: list[Found]) -> list[str]:
    return [one.path for one in found]


def _payment(fields: PaymentFields) -> Payment:
    return Payment(
        amount=_listed(fields.amount),
        currency=_listed(fields.currency),
        recipient=_listed(fields.recipient),
        paid_from=_listed(fields.paid_from),
        no_number=_paths(fields.no_number),
        not_read=_paths(fields.not_read),
        not_assigned=_paths(fields.not_assigned),
    )


def _calls_a_connector(call: ApprovalCall) -> bool:
    return call.kind == "connector_tool" or "calls.server" in call.arguments


def _never_folded(shown: Mapping[str, Any], fields: PaymentFields) -> list[str]:
    """The arguments that say who gets what, also inside a JSON text."""
    named = fields.arguments
    return [name for name in shown if name in named or says_what_is_paid(name)]


def _with_money(
    grant: Mapping[str, Any], call: ApprovalCall, fields: PaymentFields
) -> ApprovalCall:
    """``call`` with the fields of a payment (ARBORA-OPS-R918.12.4)."""
    if not _pays(grant, call):
        return call
    line = fields.note(call.arguments, connector=_calls_a_connector(call))
    return call.model_copy(
        update={"payment": _payment(fields), "note": _noted([line, call.note])}
    )


def _with_warning(call: ApprovalCall) -> ApprovalCall:
    """``call`` with a sentence for a name that can be taken for another one."""
    target = {"The target": call.target, "The name": call.name}
    said = mixed_letters(target, call.arguments)
    return call.model_copy(update={"note": _noted([*said, call.note])})


def _noted(said: list[str | None]) -> str | None:
    return in_plain_signs(" ".join(filter(None, said))) or None


def call_of(grant: Mapping[str, Any]) -> ApprovalCall:
    """What ``grant`` asks a person to approve."""
    read, _ = _form(grant)
    call = _with_warning(_all_said(read(grant)))
    shown = _in_plain_signs(call.arguments)
    fields = fields_of(shown)
    call = _with_money(grant, call, fields)
    return call.model_copy(
        update={
            "note": _noted([call.note]),
            "target": in_plain_signs(call.target),
            "name": in_plain_signs(call.name),
            "arguments": shown,
            "always_open": _never_folded(shown, fields),
        }
    )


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


def _why_asked(grant: Mapping[str, Any]) -> str:
    """Why it waits, and what a call can do that starts after a file with secrets."""
    after = _object(grant.get("asked_as")).get("after_secrets")
    return " ".join(filter(None, (_form(grant)[1], after and AFTER_SECRETS)))


def circumstances(lease: Mapping[str, Any]) -> dict[str, Any]:
    """Who asked, when, why arbora asks a person, and how many people have to agree."""
    grant = lease.get("grant") or {}
    return {
        "asked_by": _asked_by(grant).model_dump(),
        "asked_at_ms": lease.get("issued_at_ms"),
        "why_asked": _why_asked(grant),
        "approvers_needed": 1 + (grant.get("gate_two_person") is True),
        # An operator wrote the rule, so the bypass does not cover this request.
        "above_every_bypass": grant.get("gate_by_operator") is True,
    }
