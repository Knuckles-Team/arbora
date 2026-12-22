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
from dataclasses import dataclass
from typing import Any, Literal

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
GateSource = Literal["engine", "none", "default"]


class GateUnreadable(RuntimeError):
    """The gate could not be read, or its answer is malformed."""


@dataclass(frozen=True, slots=True)
class GateResolution:
    """Where one plan sits in the approval flow, stored on its plan lease."""

    gate_class: str
    approver_roles: tuple[str, ...]
    expires_in_ms: int
    source: GateSource
    #: The rule names two distinct approvers, so no single confirmation stands for it.
    two_person: bool = False
    #: The operation whose rule gates this plan, when it is not the plan's own operation
    #: (a change that weakens an approval rule is gated by the rule it replaces).
    subject: str = ""

    def as_grant(self) -> dict[str, Any]:
        return {
            "gate_class": self.gate_class,
            "approver_roles": list(self.approver_roles),
            "gate_expires_in_ms": self.expires_in_ms,
            "gate_source": self.source,
            "gate_two_person": self.two_person,
            "decide_scope": DECIDE_SCOPE,
            "gate_subject": self.subject,
        }


#: ``reader(op_id, tenant)`` returns the engine's gate answer or ``None``.
GateReader = Callable[[str, str], Awaitable[Mapping[str, Any] | None]]

STRICT_DEFAULT = GateResolution(
    STRICTEST_CLASS, DEFAULT_APPROVER_ROLES, DEFAULT_EXPIRY_MS, "default"
)

#: An explicit engine ``none`` is the graph's own answer: no approval item.
NO_APPROVAL = GateResolution("", (), DEFAULT_EXPIRY_MS, "none")


async def no_engine_answer(_op_id: str, _tenant: str) -> Mapping[str, Any] | None:
    """The reader until the engine serves the gate question: no answer."""
    return None


#: ``send(method, params, tenant)`` reaches the engine as the service identity.
GateSend = Callable[[str, dict[str, Any], str], Awaitable[Any]]


async def _seed_quietly(
    seed: Callable[[str], Awaitable[None]] | None, tenant: str
) -> None:
    """Seed the tenant's default rules; a failed seed is logged and never an answer."""
    if seed is None:
        return
    try:
        await seed(tenant)
    except Exception:
        logging.getLogger(__name__).error(
            "approval rule seed failed for tenant %s", tenant, exc_info=True
        )


def _gate_answer(op_id: str, answer: Mapping[str, Any]) -> Mapping[str, Any] | None:
    """The engine's answer as a gate mapping; ``None`` when it gives no answer."""
    gate = answer.get("gate")
    if gate == "none":
        return {"gate": "none"}
    if gate == "unresolved":
        return None
    if gate not in {"single", "two_person"}:
        raise GateUnreadable(op_id)
    expiry = answer.get("expires_after_ms")
    return {
        "gate_class": answer.get("gate_class"),
        "approver_roles": answer.get("approver_roles"),
        "expires_in_ms": DEFAULT_EXPIRY_MS if expiry is None else expiry,
        "two_person": gate == "two_person",
    }


def engine_gate_reader(
    send: GateSend, seed: Callable[[str], Awaitable[None]] | None = None
) -> GateReader:
    """Ask the engine decision capability for one operation's gate (R918.2).

    The engine answers from the tenant's approval rules. An explicit ``none`` is
    the graph's own answer and means no approval; ``unresolved`` gives no answer,
    so the strict default applies. Arbora holds no class table. ``seed(tenant)``, when
    given, seeds the tenant's default rules before its first gate is read (R918.8); a
    seed that fails never turns into an answer, the read below is the engine's own.
    """

    async def read(op_id: str, tenant: str) -> Mapping[str, Any] | None:
        await _seed_quietly(seed, tenant)
        answer = await send(
            "ApprovalGateResolve", {"request": {"operation": op_id}}, tenant
        )
        return _gate_answer(op_id, answer if isinstance(answer, Mapping) else {})

    return read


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
    )


async def resolve_gate(reader: GateReader, op_id: str, tenant: str) -> GateResolution:
    """The engine's gate for ``op_id``, or the strict default.

    A malformed answer and a failed read fail closed to the default; neither
    raises, so a plan is never minted without a gate.
    """
    try:
        answer = await reader(op_id, tenant)
    except Exception:
        logging.getLogger(__name__).debug(
            "an unreadable answer is no answer", exc_info=True
        )
        return STRICT_DEFAULT
    if not isinstance(answer, Mapping):
        return STRICT_DEFAULT
    return _parse(answer) or STRICT_DEFAULT


async def current_gate(reader: GateReader, op_id: str, tenant: str) -> GateResolution:
    """The gate a confirmation is judged by; unlike :func:`resolve_gate` it can fail.

    A plan may be issued under the strict default when the engine does not answer. It may
    not be consumed that way: the default asks for no approval item, so an outage would
    lift the gate of a plan.

    Raises:
        GateUnreadable: the read failed or answered something no gate looks like.
    """
    try:
        answer = await reader(op_id, tenant)
    except Exception as error:
        raise GateUnreadable(op_id) from error
    if answer is None:
        return STRICT_DEFAULT
    gate = _parse(answer) if isinstance(answer, Mapping) else None
    if gate is None:
        raise GateUnreadable(op_id)
    return gate
