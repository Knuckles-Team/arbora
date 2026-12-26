"""What one approval covers beside its own operation (ARBORA-OPS-R918.20).

Some operations are carried out by another one: ``orders.paper_submit`` calls the order
tool of the venue. An approval covers the operation that the person read and the one inner
call which that operation makes by its own definition, with exactly the arguments that the
plan was made for. The list of such operations is closed (``arbora.api.ops.inner_calls``).
Every other inner call is judged by its own rule.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from arbora.api.domain.finance.money_operations import MONEY_OPERATIONS
from arbora.api.invoke.action_class import CALLED_TOOL_OPERATION, JointClass
from arbora.core.claims import params_digest

__all__ = [
    "NESTED_KEY",
    "ApprovedInner",
    "InnerCall",
    "InnerPlan",
    "NestedCall",
    "gate_key",
    "nested_key",
    "shown_calls",
]

#: Every inner call is journaled under a key of this form; no caller may send one.
NESTED_KEY = "nested:"


@dataclass(frozen=True, slots=True)
class InnerCall:
    """The call that an operation makes by its own definition, derived from its params."""

    op_id: str
    arguments: Mapping[str, Any]
    #: False when the caller chooses the target: such a call needs its own approval.
    covered: bool = True


@dataclass(frozen=True, slots=True)
class InnerPlan:
    """The inner call as the plan of the outer operation holds it."""

    op_id: str
    #: The class whose approval rule gates the inner call on its own.
    action_class: str
    effect: str
    arguments_digest: str
    server: str = ""
    tool: str = ""
    built_in_rule: bool = False
    #: Only a person approves the inner call, unless it is known otherwise
    #: (ARBORA-OPS-R918.29).
    only_a_person: bool = True
    #: The digest of the called tool's definition (ARBORA-OPS-R918.54).
    definition: str = ""
    #: The inner call pays, unless it is known otherwise (ARBORA-OPS-R918.72).
    pays: bool = True

    @classmethod
    def of(cls, op: Any, judged: str, arguments: Mapping[str, Any]) -> InnerPlan:
        called = op.id == CALLED_TOOL_OPERATION
        return cls(
            op.id,
            judged,
            op.effect.value,
            params_digest(arguments),
            str(arguments["server"]) if called else "",
            str(arguments["tool"]) if called else "",
            op.built_in_rule,
            op.only_a_person,
            op.definition,
            _moves_money(op),
        )

    def as_text(self) -> str:
        """The part of the plan binding; a plan whose inner call changed is another plan."""
        named = {name: getattr(self, name) for name in self.__slots__}
        return json.dumps(named, sort_keys=True, ensure_ascii=False)


@dataclass(frozen=True, slots=True)
class ApprovedInner:
    """The one inner call that the consumed plan of the running operation covers."""

    plan_ref: str
    #: The binding of the outer plan, for whoever asks for its approval again.
    binding: Any
    #: The class whose rules gated the outer plan.
    action_class: str
    call: InnerPlan

    def covers(self, op: Any, arguments: Mapping[str, Any]) -> bool:
        """Whether this is that call: operation, effect, tool and arguments are the same."""
        return (
            op.id,
            op.effect.value,
            op.definition,
            params_digest(arguments),
        ) == (
            self.call.op_id,
            self.call.effect,
            self.call.definition,
            self.call.arguments_digest,
        )


@dataclass(frozen=True, slots=True)
class NestedCall:
    """Marks a call that a handler makes; only code of the process can pass it."""

    approved: ApprovedInner | None = None


#: The effects that a rule for an ordinary write does not decide about.
_GRAVE = frozenset({"destructive", "admin"})


def _own_key(op: Any, judged: str) -> str:
    """The class of a plan without an inner call.

    A called tool may have the built-in rule, and so has what an agent run asks for.
    """
    if op.built_in_rule:
        return JointClass("", judged, False, True, True).key()
    return judged


def gate_key(op: Any, judged: str, inner: str) -> str:
    """The class whose rules gate a plan of ``op``; ``inner`` is ``PlanBinding.inner``.

    The rule of the operation also stands for an inner write. It stands for a destructive
    or administrative inner call only when the operation itself is one or moves money. The
    rule of the inner call never stands for such an operation, and neither does the
    built-in rule of a called tool.
    """
    if not inner:
        return _own_key(op, judged)
    call = json.loads(inner)
    grave = op.effect.value in _GRAVE or op.id in MONEY_OPERATIONS
    alone = call["effect"] in _GRAVE and not grave
    # The built-in rule counts only where the inner call has to have a rule of its own.
    built_in = min(alone, call["built_in_rule"])
    return JointClass(
        judged, call["action_class"], grave, alone, built_in, op.built_in_rule
    ).key()


def inner_effect_of(text: str) -> str:
    """The effect named in ``PlanBinding.inner``, or empty."""
    return str(json.loads(text)["effect"]) if text else ""


def inner_definition(text: str) -> str:
    """The digest of the tool that ``PlanBinding.inner`` names, or empty."""
    return str(json.loads(text).get("definition", "")) if text else ""


def needs_a_person(inner: str) -> bool:
    """Whether only a person approves the call that ``PlanBinding.inner`` names."""
    return bool(inner) and json.loads(inner)["only_a_person"] is not False


def _moves_money(op: Any) -> bool:
    return op.pays or op.id in MONEY_OPERATIONS


def is_payment(grant: Mapping[str, Any]) -> bool:
    """Whether the call of a plan pays, by its binding or its grant (ARBORA-OPS-R918.72).

    It is an own operation that moves money, a connector tool that pays, or an operation
    whose inner call does. A plan that does not say it counts as a payment.
    """
    inner = str(grant.get("inner") or "")
    return any(
        (
            grant.get("op_id") in MONEY_OPERATIONS,
            grant.get("pays", "yes") != "",
            bool(inner) and json.loads(inner).get("pays") is not False,
        )
    )


def leads_to_payment(op: Any, inner: InnerPlan | None) -> bool:
    """The same before there is a plan: ``op`` pays, or the call that it hands on does."""
    return any(
        (
            op.id in MONEY_OPERATIONS,
            op.pays,
            inner is not None and inner.pays,
        )
    )


def inner_text(inner: InnerPlan | None) -> str:
    """The part of a plan binding for ``inner``; empty when the plan covers no call."""
    return "" if inner is None else inner.as_text()


def approved_inner(context: Any, key_suffix: str | None) -> ApprovedInner | None:
    """What the running operation may hand on; a further call of it stands alone."""
    return None if key_suffix else getattr(context, "inner", None)


def nested_key(outer: str | None, op_id: str, suffix: str | None) -> str | None:
    """The key of one inner call: the same outer request gives the same key again."""
    if not outer:
        return None
    named = json.dumps([outer, op_id, suffix], ensure_ascii=False)
    return NESTED_KEY + hashlib.sha256(named.encode()).hexdigest()


def shown_calls(inner: InnerPlan | None) -> dict[str, str]:
    """What the approver reads of the inner call, beside the operation's own arguments."""
    if inner is None:
        return {}
    named = {"op": inner.op_id, "server": inner.server, "tool": inner.tool}
    return {f"calls.{name}": value for name, value in named.items() if value}
