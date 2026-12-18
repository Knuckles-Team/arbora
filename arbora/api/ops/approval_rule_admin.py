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
gate. Each is one edge of the rule machine of ``ARBORA-OPS-R992``: the state is stored on
the rule's node, so the seed never writes its default beside an operator's choice or back
over a removal, and a removal keeps the node as ``Stripped``.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

import msgpack
from pydantic import Field

from arbora.api.invoke.approval_rules import (
    OPERATOR_ROLE,
    ApprovalRuleTransitionIllegal,
    RuleEvent,
    RuleState,
    rule_node_id,
    rule_properties,
    rule_state_of,
    stripped_properties,
    transition,
)
from arbora.api.invoke.gate_class import (
    GATE_CLASSES,
    GateClass,
    GateReader,
    GateResolution,
    resolve_gate,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import _common
from arbora.api.ops.approvals import caller_roles
from arbora.api.ops.engine_calls import engine_send, engine_send_as_process, node_rows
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


class RuleSetParams(_common.Params):
    action_kind: str = Field(min_length=1, max_length=256)
    required_role: str = Field(min_length=1, max_length=128)
    quorum: Literal[1, 2] = 1
    gate_class: GateClass = "production_qa"
    expiry_ms: int = Field(default=_MAX_EXPIRY_MS, ge=_MIN_EXPIRY_MS, le=_MAX_EXPIRY_MS)


class RuleRemoveParams(_common.Params):
    action_kind: str = Field(min_length=1, max_length=256)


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


async def gate_subject(
    op_id: str, params: Mapping[str, Any], reader: GateReader, tenant: str
) -> str:
    """The operation whose rule gates this plan: the replaced rule's, for a weakening."""
    if op_id not in RULE_OPERATIONS:
        return op_id
    kind = str(params.get("action_kind", ""))
    if not kind:
        return op_id
    existing = await resolve_gate(reader, kind, tenant)
    if op_id == "approvals.rules.remove":
        changed = weakens(
            existing, role=None, quorum=1, gate_class=None, expiry_ms=None
        )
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


async def _held_node(context: Any, node_id: str) -> Mapping[str, Any] | None:
    """The stored rule node of the caller's tenant, or ``None`` when there is none."""
    answer = await engine_send(context, "GetNodePropertiesBatch", {"node_ids": [node_id]})
    for found, props in node_rows(answer):
        if found == node_id and props:
            return props
    return None


def _illegal(illegal: ApprovalRuleTransitionIllegal) -> OperationRefused:
    return OperationRefused(
        illegal.code,
        {
            "machine": illegal.machine,
            "from_state": str(illegal.from_state),
            "event": str(illegal.event),
        },
    )


async def _store_rule(
    context: Any,
    node_id: str,
    held: Mapping[str, Any] | None,
    state: RuleState,
    properties: Mapping[str, Any],
) -> None:
    """Write the node of the edge: create when absent, else compare-and-set on the state.

    One writer of two concurrent events wins; the other finds the state moved and
    refuses ``REVISION_CONFLICT``. A node that predates the stored state is replaced.
    """
    if held is None:
        won = await engine_send_as_process(
            context,
            "CreateNodeIfAbsent",
            {"node_id": node_id, "properties_msgpack": _pack(properties)},
        )
    elif "rule_state" not in held:
        won = await engine_send_as_process(
            context,
            "AddNode",
            {"node_id": node_id, "properties_msgpack": _pack(properties)},
        )
    else:
        won = await engine_send_as_process(
            context,
            "CompareAndSetNodeFields",
            {
                "node_id": node_id,
                "conditions_msgpack": _pack({"rule_state": state.value}),
                "updates_msgpack": _pack(properties),
            },
        )
    if won is not True:
        raise OperationRefused("REVISION_CONFLICT", {"node_id": node_id})


async def _fire(
    context: Any, kind: str, event: RuleEvent
) -> tuple[str, Mapping[str, Any] | None, RuleState, RuleState]:
    """The node, its held state and the state the event moves it to, or the refusal."""
    tenant = str(context.caller.tenant)
    node_id = rule_node_id(tenant, kind)
    held = await _held_node(context, node_id)
    state = rule_state_of(held, tenant)
    try:
        return node_id, held, state, transition(state, event)
    except ApprovalRuleTransitionIllegal as illegal:
        raise _illegal(illegal) from illegal


async def handle_rule_set(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Replace one operation's approval rule with the operator's choice."""
    tenant = str(context.caller.tenant)
    await _require_rule_authority(context, params["action_kind"])
    node_id, held, state, target = await _fire(
        context, params["action_kind"], RuleEvent.SET
    )
    properties = rule_properties(
        tenant,
        params["action_kind"],
        role=params["required_role"],
        quorum=int(params["quorum"]),
        gate_class=params["gate_class"],
        expiry_ms=int(params["expiry_ms"]),
        state=target,
    )
    await _store_rule(context, node_id, held, state, properties)
    return {"value": {"rule": properties, "changed_by": str(context.caller.principal)}}


async def handle_rule_remove(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Remove one operation's approval rule; the operation then needs the strict default."""
    tenant = str(context.caller.tenant)
    await _require_rule_authority(context, params["action_kind"])
    node_id, held, state, _target = await _fire(
        context, params["action_kind"], RuleEvent.REMOVE
    )
    await _store_rule(
        context,
        node_id,
        held,
        state,
        stripped_properties(tenant, params["action_kind"]),
    )
    return {
        "value": {
            "removed": params["action_kind"],
            "changed_by": str(context.caller.principal),
        }
    }


def _op(op_id: str, summary: str, params: Any, handler: str) -> OpSpec:
    return OpSpec(
        id=op_id,
        verb=Verb.ACT,
        summary=summary,
        examples=(summary.lower(),),
        params=params,
        result=RuleResult,
        binding=Composite(handler=f"arbora.api.ops.approval_rule_admin.{handler}"),
        effect=Effect.WRITE,
        executor=Executor.SERVICE,
        subject=SubjectRef(source=SubjectSource.CALLER_TENANT),
        idempotency=Idempotency.KEY_REQUIRED,
        audit=AuditClass.IDENTITY_CHAIN,
        scopes=frozenset({SCOPE}),
        executor_scopes=frozenset({SCOPE}),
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
        ),
    )


specs = operations
