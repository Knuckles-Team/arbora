"""A person changes an approval rule through this operation (ARBORA-OPS-R918.10).

Approval rules are ``ApprovalRule`` nodes the engine reads to decide who approves an
operation, and the engine lets only its System identity write one (MEDULLA-IDENTITY-R760.8):
a person or an agent cannot create, change or remove one through a generic graph write. So
a rule changes here. The caller is an undelegated human who holds the ``operator`` role,
and only that role: a role the rule names approves the operation, it never edits the rule.
A change that weakens an existing rule (a lower quorum, a removal of a two-person rule,
another required role, a less strict gate class, a longer expiry) is gated by the rule it
replaces, through the ordinary plan approval gate: the plan files an approval item for that
rule's approver roles, and a two-person rule needs a second person. The write is made
with the process identity after those checks. ``approvals.rules.set`` replaces the operation's rule and
``approvals.rules.remove`` removes it, so the operation falls back to the strict default
gate. Both mark the operation as handled by the seed, so the seed never writes its default
beside an operator's choice or back over a removal.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

import msgpack
from pydantic import Field

from arbora.api.invoke.action_class import parent_class
from arbora.api.invoke.approval_rules import (
    OPERATOR_ROLE,
    rule_properties,
    seed_marker,
)
from arbora.api.invoke.gate_class import (
    GATE_CLASSES,
    GateClass,
    GateReader,
    GateResolution,
    current_gate,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.rule_origin import (
    RuleOrigin,
    origin_properties,
    rule_node_id,
)
from arbora.api.ops import _common
from arbora.api.ops.approvals import caller_roles
from arbora.api.ops.engine_calls import PROCESS_SCOPE, engine_send_as_process
from arbora.api.registry import (
    AuditClass,
    Composite,
    Confirm,
    Effect,
    Executor,
    Idempotency,
    OpSpec,
    PrincipalRule,
    SubjectRef,
    SubjectSource,
    Verb,
)

SCOPE = "approvals:decide"
RULE_OPERATIONS = frozenset({"approvals.rules.set", "approvals.rules.remove"})
_MIN_EXPIRY_MS = 60_000
_MAX_EXPIRY_MS = 24 * 60 * 60 * 1000


#: One class; the key of a pair begins with a bracket and has no rule of its own.
_ACTION_KIND = Field(min_length=1, max_length=256, pattern=r"^[^\[]")


class RuleSetParams(_common.Params):
    action_kind: str = _ACTION_KIND
    required_role: str = Field(min_length=1, max_length=128)
    quorum: Literal[1, 2] = 1
    gate_class: GateClass = "production_qa"
    expiry_ms: int = Field(default=_MAX_EXPIRY_MS, ge=_MIN_EXPIRY_MS, le=_MAX_EXPIRY_MS)


class RuleRemoveParams(_common.Params):
    action_kind: str = _ACTION_KIND


class RuleResult(_common.Params):
    value: dict[str, Any]


def _pack(value: Mapping[str, Any]) -> bytes:
    return msgpack.packb(dict(value), use_bin_type=True)


async def _require_rule_authority(context: Any, action_kind: str) -> None:
    """Only the operator role changes a rule; a role the rule names only approves."""
    if OPERATOR_ROLE not in caller_roles(context.caller):
        raise OperationRefused(
            "POLICY_DENIED",
            {
                "reason": "changing an approval rule needs the operator role",
                "approver_roles": [OPERATOR_ROLE],
            },
        )


def weakens(
    existing: GateResolution,
    *,
    role: str | None,
    quorum: int,
    gate_class: str | None,
    expiry_ms: int | None,
) -> bool:
    """Whether a replacement is less strict than the engine rule it replaces.

    ``role`` None with ``gate_class`` None is a removal. Only a rule the engine
    named is compared: without one the operation sits on the strict default and
    any rule an operator writes is a first choice, not a weakening.
    """
    if existing.source != "engine":
        return False
    held = 2 if existing.two_person else 1
    if quorum < held:
        return True
    if role is None:
        return existing.two_person
    if set(existing.approver_roles) != {role}:
        return True
    if _looser_class(gate_class, existing.gate_class):
        return True
    return expiry_ms is not None and expiry_ms > existing.expires_in_ms


def _looser_class(new: str | None, held: str) -> bool:
    """Whether ``new`` is a less strict gate class than ``held`` (the closed list, strictest first)."""
    order = [str(name) for name in GATE_CLASSES]
    return new in order and held in order and order.index(new) > order.index(held)


async def _removal_weakens(
    kind: str, existing: GateResolution, reader: GateReader, tenant: str
) -> bool:
    """Whether the operation is gated less strictly once its rule is gone.

    A called tool then falls back to the rule of ``fleet.call`` (ARBORA-OPS-R867.4), so its
    rule is compared with that one; any other operation falls back to the strict default.
    """
    parent = parent_class(kind)
    next_gate = None if parent is None else await current_gate(reader, parent, tenant)
    if next_gate is None or next_gate.source == "default":
        return weakens(existing, role=None, quorum=1, gate_class=None, expiry_ms=None)
    if next_gate.source == "none":
        return existing.source == "engine"
    return weakens(
        existing,
        role=",".join(next_gate.approver_roles),
        quorum=2 if next_gate.two_person else 1,
        gate_class=next_gate.gate_class,
        expiry_ms=next_gate.expires_in_ms,
    )


async def gate_subject(
    op_id: str, params: Mapping[str, Any], reader: GateReader, tenant: str
) -> str:
    """The operation whose rule gates this plan: the replaced rule's, for a weakening."""
    if op_id not in RULE_OPERATIONS:
        return op_id
    kind = str(params.get("action_kind", ""))
    if not kind:
        return op_id
    # A rule that cannot be read is not "no rule": the change then waits.
    existing = await current_gate(reader, kind, tenant)
    if op_id == "approvals.rules.remove":
        changed = await _removal_weakens(kind, existing, reader, tenant)
    else:
        new = RuleSetParams.model_validate(dict(params))
        changed = weakens(
            existing,
            role=new.required_role,
            quorum=int(new.quorum),
            gate_class=new.gate_class,
            expiry_ms=new.expiry_ms,
        )
    return kind if changed else op_id


async def _mark_handled(context: Any, tenant: str, action_kind: str) -> None:
    marker_id, marker = seed_marker(tenant, action_kind)
    await engine_send_as_process(
        context,
        "CreateNodeIfAbsent",
        {"node_id": marker_id, "properties_msgpack": _pack(marker)},
    )


async def handle_rule_set(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Replace one operation's approval rule with the operator's choice."""
    tenant = str(context.caller.tenant)
    await _require_rule_authority(context, params["action_kind"])
    properties = rule_properties(
        tenant,
        params["action_kind"],
        role=params["required_role"],
        quorum=int(params["quorum"]),
        gate_class=params["gate_class"],
        expiry_ms=int(params["expiry_ms"]),
    ) | origin_properties(RuleOrigin.OPERATOR, str(context.caller.principal))
    await engine_send_as_process(
        context,
        "AddNode",
        {
            "node_id": rule_node_id(tenant, params["action_kind"]),
            "properties_msgpack": _pack(properties),
        },
    )
    await _mark_handled(context, tenant, params["action_kind"])
    return {
        "value": {
            "rule": properties,
            "changed_by": str(context.caller.principal),
            "above_every_bypass": True,
        }
    }


async def handle_rule_remove(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Remove one operation's approval rule; the operation then needs the strict default."""
    tenant = str(context.caller.tenant)
    await _require_rule_authority(context, params["action_kind"])
    await _mark_handled(context, tenant, params["action_kind"])
    await engine_send_as_process(
        context,
        "RemoveNode",
        {"node_id": rule_node_id(tenant, params["action_kind"])},
    )
    return {
        "value": {
            "removed": params["action_kind"],
            "changed_by": str(context.caller.principal),
        }
    }


def _op(
    op_id: str,
    summary: str,
    params: Any,
    handler: str,
    effect: Effect = Effect.WRITE,
) -> OpSpec:
    return OpSpec(
        id=op_id,
        verb=Verb.ACT,
        summary=summary,
        examples=(summary.lower(),),
        params=params,
        result=RuleResult,
        binding=Composite(handler=f"arbora.api.ops.approval_rule_admin.{handler}"),
        effect=effect,
        executor=Executor.SERVICE,
        subject=SubjectRef(source=SubjectSource.CALLER_TENANT),
        idempotency=Idempotency.KEY_REQUIRED,
        audit=AuditClass.IDENTITY_CHAIN,
        scopes=frozenset({SCOPE}),
        executor_scopes=frozenset({PROCESS_SCOPE}),
        principals=PrincipalRule.HUMAN_UNDELEGATED,
        confirm=Confirm.PLAN,
    )


def operations() -> tuple[OpSpec, ...]:
    return (
        _op(
            "approvals.rules.set",
            "Set the approval rule of one operation",
            RuleSetParams,
            "handle_rule_set",
        ),
        _op(
            "approvals.rules.remove",
            "Remove the approval rule of one operation",
            RuleRemoveParams,
            "handle_rule_remove",
            Effect.DESTRUCTIVE,
        ),
    )


specs = operations
