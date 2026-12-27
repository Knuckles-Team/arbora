"""The approval gate of a plan: class, approver roles and expiry (ARBORA-OPS-R918.2).

When the pipeline mints a ``plan_ref`` it asks the engine decision capability
which gate class the operation sits in, which roles may approve it and how long
the plan stays open. Arbora holds no class table. The engine's answer is read
through :data:`GateReader`; an operation the engine does not answer for, an
unreadable answer and a failed read all resolve to the strictest class and the
decide scope, so an unknown operation is never easier to approve than a known
one.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Any, Literal

from arbora.api.invoke.action_class import JointClass, joint_of, parent_class
from arbora.api.invoke.rule_origin import RuleOrigin, origin_of

#: The closed class set, strictest first.
GateClass = Literal["legal_filing", "money_movement", "publishing", "production_qa"]
GATE_CLASSES: tuple[GateClass, ...] = (
    "legal_filing",
    "money_movement",
    "publishing",
    "production_qa",
)
STRICTEST_CLASS = GATE_CLASSES[0]
#: The scope and role every approver holds when the engine names no others.
DECIDE_SCOPE = "approvals:decide"
DEFAULT_APPROVER_ROLES: tuple[str, ...] = ("action-approvers",)
#: A plan the engine names no expiry for stays open for the plan lease span.
DEFAULT_EXPIRY_MS = 600_000
MAX_EXPIRY_MS = 24 * 60 * 60 * 1000

#: ``engine``: the engine named a gate. ``none``: the engine answered that the
#: operation needs no approval. ``default``: no usable answer, so the strict gate.
#: ``builtin``: the engine answered that no rule covers a called tool that needs one.
GateSource = Literal["engine", "builtin", "none", "default"]
#: The sources of a gate that a person can satisfy: the plan files an approval item.
ASKING_SOURCES = frozenset({"engine", "builtin"})


class GateUnreadable(RuntimeError):
    """The gate could not be read, or its answer is malformed."""


class DefaultsMissing(GateUnreadable):
    """The engine holds no rule for it, and arbora has not stored the default ones yet."""


class NoPlan(RuntimeError):
    """There is no plan for this call, and the message says why."""


class NoCommonRole(NoPlan):
    """The rules of an operation and of its inner call name no role in common."""


@dataclass(frozen=True, slots=True)
class GateResolution:
    """Where one plan sits in the approval flow, stored on its plan lease."""

    gate_class: str
    approver_roles: tuple[str, ...]
    expires_in_ms: int
    source: GateSource
    #: The rule names two distinct approvers, so no single confirmation stands for it.
    two_person: bool = False
    #: The action class whose rule gates this plan, when it is not the plan's own operation:
    #: the called tool of a connector call (ARBORA-OPS-R867.4), or the replaced rule's
    #: operation for a change that weakens an approval rule.
    subject: str = ""
    #: An operator wrote the rule, so no bypass takes the place of the person it names.
    by_operator: bool = False

    @property
    def asks(self) -> bool:
        """Whether an approval item is filed under this gate."""
        return self.source in ASKING_SOURCES

    def for_question(self, asked: Mapping[str, Any]) -> GateResolution:
        """This gate with the time of the question ``asked``, which ends with its run.

        That can be less than the rule gives, and never more (ARBORA-PTE-R005.1).
        """
        ends = asked.get("gate_expires_in_ms")
        if not isinstance(ends, int):
            return self
        return replace(self, expires_in_ms=min(ends, self.expires_in_ms))

    def as_grant(self) -> dict[str, Any]:
        return {
            "gate_class": self.gate_class,
            "approver_roles": list(self.approver_roles),
            "gate_expires_in_ms": self.expires_in_ms,
            "gate_source": self.source,
            "gate_two_person": self.two_person,
            "decide_scope": DECIDE_SCOPE,
            "gate_subject": self.subject,
            "gate_by_operator": self.by_operator,
        }


#: ``reader(op_id, tenant)`` returns the engine's gate answer or ``None``.
GateReader = Callable[[str, str], Awaitable[Mapping[str, Any] | None]]

STRICT_DEFAULT = GateResolution(
    STRICTEST_CLASS, DEFAULT_APPROVER_ROLES, DEFAULT_EXPIRY_MS, "default"
)

#: The rule of a called tool that no stored rule covers (ARBORA-OPS-R918.28): one person,
#: this one call, the same as the seeded rule of arbora's own destructive operations.
BUILT_IN = GateResolution("production_qa", ("operator",), MAX_EXPIRY_MS, "builtin")

#: An explicit engine ``none`` is the graph's own answer: no approval item.
NO_APPROVAL = GateResolution("", (), DEFAULT_EXPIRY_MS, "none")
#: Root of the host approved this for named people already, and each of them confirms it
#: with a new sign-in (ARBORA-OPS-R918.29.1). No second approver is asked for it, unless
#: the tenant stores a rule of its own.
ALLOWED_BY_THE_HOST = frozenset({"approvals.bypass.on"})


async def no_engine_answer(_op_id: str, _tenant: str) -> Mapping[str, Any] | None:
    """The reader until the engine serves the gate question: no answer."""
    return None


#: ``send(method, params, tenant)`` reaches the engine as the service identity.
GateSend = Callable[[str, dict[str, Any], str], Awaitable[Any]]


#: ``seeded(tenant)``: whether the default rules of the tenant are there; it may wait.
SeedCheck = Callable[[str], Awaitable[bool]]


async def _always_seeded(_tenant: str) -> bool:
    return True


def _rule_answer(answer: Mapping[str, Any]) -> Mapping[str, Any]:
    expiry = answer.get("expires_after_ms")
    return {
        "gate_class": answer.get("gate_class"),
        "approver_roles": answer.get("approver_roles"),
        "expires_in_ms": DEFAULT_EXPIRY_MS if expiry is None else expiry,
        "two_person": answer.get("gate") == "two_person",
    }


#: What each engine gate means to ``resolve_gate``; ``None`` says that no rule exists.
_GATE_ANSWERS: Mapping[str, Callable[[Mapping[str, Any]], Mapping[str, Any] | None]] = (
    MappingProxyType(
        {
            "none": lambda _: {"gate": "none"},
            "single": _rule_answer,
            "two_person": _rule_answer,
            "unresolved": lambda _: None,
        }
    )
)


def _gate_answer(answer: Any) -> Mapping[str, Any] | None:
    """One engine answer. An unknown one is unreadable (empty), never "no rule"."""
    if not isinstance(answer, Mapping):
        return {}
    known = _GATE_ANSWERS.get(str(answer.get("gate")))
    return {} if known is None else known(answer)


def _known_gate(
    op_id: str, gate: Mapping[str, Any] | None, complete: bool
) -> Mapping[str, Any] | None:
    """``gate``; "no rule" is an answer only when the default rules are ``complete``."""
    if gate is None and not complete:
        raise DefaultsMissing(f"{op_id}: the default rules are not seeded")
    return gate


def engine_gate_reader(
    send: GateSend, seeded: SeedCheck = _always_seeded
) -> GateReader:
    """Ask the engine decision capability for one operation's gate (R918.2).

    The engine answers from the tenant's approval rules. An explicit ``none`` is
    the graph's own answer and means no approval; ``unresolved`` gives no answer,
    so the strict default applies. Arbora holds no class table. ``seeded(tenant)`` seeds
    the tenant's default rules before its first gate is read (R918.8). Without them "no
    rule" says nothing: the read then raises, so a plan cannot be confirmed. A rule that
    the engine does hold counts all the same.

    The reader raises:
        GateUnreadable: the engine names no rule and the default rules are not there.
    """

    async def read(op_id: str, tenant: str) -> Mapping[str, Any] | None:
        complete = await seeded(tenant)
        answer = await send(
            "ApprovalGateResolve", {"request": {"operation": op_id}}, tenant
        )
        gate = _known_gate(op_id, _gate_answer(answer), complete)
        return await _with_origin(gate, send, op_id, tenant)

    return read


async def _with_origin(
    gate: Mapping[str, Any] | None, send: GateSend, op_id: str, tenant: str
) -> Mapping[str, Any] | None:
    """``gate`` with who wrote it, when it is a rule that asks somebody."""
    if not gate or "gate_class" not in gate:
        return gate
    return {**gate, "origin": await origin_of(send, op_id, tenant)}


def _parse(answer: Mapping[str, Any]) -> GateResolution | None:
    if answer.get("gate") == "none":
        return NO_APPROVAL
    gate_class = answer.get("gate_class")
    roles = answer.get("approver_roles")
    expiry = answer.get("expires_in_ms")
    if gate_class not in GATE_CLASSES:
        return None
    if not isinstance(roles, list | tuple) or not roles:
        return None
    if not all(isinstance(role, str) and role for role in roles):
        return None
    if isinstance(expiry, bool) or not isinstance(expiry, int):
        return None
    if not 0 < expiry <= MAX_EXPIRY_MS:
        return None
    return GateResolution(
        str(gate_class),
        tuple(roles),
        expiry,
        "engine",
        two_person=answer.get("two_person") is True,
        by_operator=answer.get("origin") != RuleOrigin.DEFAULT,
    )


async def _read_rule(
    reader: GateReader, name: str, tenant: str
) -> Mapping[str, Any] | None:
    """The rule of ``name``; without one, the rule of the class above it."""
    answer = await reader(name, tenant)
    parent = parent_class(name)
    if answer is not None or parent is None:
        return answer
    return await reader(parent, tenant)


#: One stored rule gates a plan alone; a default is stricter than no approval.
_STRICTEST_FIRST = ("engine", "builtin", "default", "none")


def _missing_rule(
    joint: JointClass, outer: GateResolution, inner: GateResolution
) -> GateResolution | None:
    """The default of the first class that needs a rule of its own and has none."""
    needed = ((outer, joint.outer_alone), (inner, joint.inner_alone))
    missing = next((g for g, alone in needed if alone and g.source == "default"), None)
    return _with_both(missing, outer, inner)


def _with_both(
    gate: GateResolution | None, outer: GateResolution, inner: GateResolution
) -> GateResolution | None:
    """``gate``, with what either rule demands of a person."""
    if gate is None:
        return None
    return replace(
        gate,
        two_person=outer.two_person or inner.two_person,
        by_operator=outer.by_operator or inner.by_operator,
    )


def _together(
    joint: JointClass, outer: GateResolution, inner: GateResolution
) -> GateResolution:
    """The one gate of an operation and its inner call (ARBORA-OPS-R918.20).

    With two rules the approver has to satisfy both. One rule alone gates the plan, unless
    ``joint`` says that the one without a rule needs its own. Without any rule the strict
    default of either stays.

    Raises:
        NoCommonRole: nobody could satisfy both rules.
    """
    missing = _missing_rule(joint, outer, inner)
    if missing is not None:
        return missing
    return _combined(outer, inner)


def _combined(outer: GateResolution, inner: GateResolution) -> GateResolution:
    if outer.asks and inner.asks:
        return _both(outer, inner)
    return min(outer, inner, key=lambda gate: _STRICTEST_FIRST.index(gate.source))


def _both(one: GateResolution, other: GateResolution) -> GateResolution:
    roles = tuple(role for role in one.approver_roles if role in other.approver_roles)
    if not roles:
        raise NoCommonRole("no role satisfies both approval rules")
    return GateResolution(
        min(one.gate_class, other.gate_class, key=_strictness),
        roles,
        min(one.expires_in_ms, other.expires_in_ms),
        max(one.source, other.source, key=_STRICTEST_FIRST.index),
        two_person=max(one.two_person, other.two_person),
        by_operator=max(one.by_operator, other.by_operator),
    )


def _strictness(gate_class: str) -> int:
    return [str(known) for known in GATE_CLASSES].index(gate_class)


async def _read_or_raise(reader: GateReader, name: str, tenant: str) -> Any:
    try:
        return await _read_rule(reader, name, tenant)
    except DefaultsMissing:
        raise
    except Exception as error:
        raise GateUnreadable(name) from error


def _without_a_rule(name: str) -> GateResolution:
    return NO_APPROVAL if name in ALLOWED_BY_THE_HOST else STRICT_DEFAULT


async def _resolved(reader: GateReader, name: str, tenant: str) -> GateResolution:
    """The gate of one class; an unreadable answer raises.

    Raises:
        GateUnreadable: the read failed or answered something no gate looks like.
    """
    answer = await _read_or_raise(reader, name, tenant)
    if answer is None:
        return _without_a_rule(name)
    gate = _parse(answer) if isinstance(answer, Mapping) else None
    if gate is None:
        raise GateUnreadable(name)
    return gate


async def _called_gate(
    reader: GateReader, joint: JointClass, tenant: str
) -> GateResolution:
    """The stored rule of the inner call, or the built-in one where the pair allows it.

    An answer that cannot be read raises and is never taken for "no rule". A stored
    "no approval" does not lift the question for a call that has the built-in rule.
    """
    gate = await _resolved(reader, joint.inner, tenant)
    return BUILT_IN if joint.inner_built_in and not gate.asks else gate


async def resolve_gate(reader: GateReader, op_id: str, tenant: str) -> GateResolution:
    """The engine's gate for ``op_id``, or the strict default.

    A malformed answer and a failed read fail closed to the default; neither
    raises, so a plan is never minted without a gate. A called tool without a rule of
    its own is gated by the rule of ``fleet.call`` (ARBORA-OPS-R867.4).

    Raises:
        NoCommonRole: the rules are readable and nobody can satisfy both.
    """
    try:
        return await current_gate(reader, op_id, tenant)
    except GateUnreadable:
        logging.getLogger(__name__).debug(
            "an unreadable answer is no answer", exc_info=True
        )
        return STRICT_DEFAULT


async def current_gate(reader: GateReader, op_id: str, tenant: str) -> GateResolution:
    """The gate a confirmation is judged by; unlike :func:`resolve_gate` it can fail.

    A plan may be issued under the strict default when the engine does not answer. It may
    not be consumed that way: the default asks for no approval item, so an outage would
    lift the gate of a plan.

    Raises:
        GateUnreadable: the read failed or answered something no gate looks like.
    """
    joint = joint_of(op_id)
    if joint is None:
        return await _resolved(reader, op_id, tenant)
    return await _joint_gate(reader, joint, tenant)


async def _joint_gate(
    reader: GateReader, joint: JointClass, tenant: str
) -> GateResolution:
    if not joint.outer:
        return await _called_gate(reader, joint, tenant)
    outer = await _resolved(reader, joint.outer, tenant)
    inner = await _called_gate(reader, joint, tenant)
    return _for_a_run(joint, _together(joint, outer, inner))


def _for_a_run(joint: JointClass, gate: GateResolution) -> GateResolution:
    """The built-in rule for what a run asks for and no rule covers."""
    return BUILT_IN if joint.asked and not gate.asks else gate
