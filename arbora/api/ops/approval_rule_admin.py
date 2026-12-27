"""An operator sets an approval rule and takes it back (ARBORA-OPS-R918.10, R918.43).

Approval rules are ``ApprovalRule`` nodes the engine reads to decide who approves an
operation, and the engine lets only its System identity write one (MEDULLA-IDENTITY-R760.8):
a person or an agent cannot create, change or remove one through a generic graph write. So
a rule changes here. The caller is an undelegated human who holds the ``operator`` role,
and only that role: a role the rule names approves the operation, it never edits the rule.

A change that asks less than what stands now is gated by what it replaces, through the
ordinary plan approval gate. What stands is the stored rule and, without one, arbora's own
default. So a first rule can loosen too. Taking back an operator's rule always does, because
the bypass counts again: it is gated by that rule. Arbora's default is stored in its place
at once, and the marker of the seed keeps who took which rule back, and when. The write is
made with the process identity after those checks.

A rule for two people can not be set: a decision holds one person, so nobody could ever
approve under it, or take it back (ARBORA-OPS-R918.24).
"""

from __future__ import annotations

import json
import time
from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Any, Literal

import msgpack
from pydantic import Field

from arbora.api.invoke.approval_rules import (
    OPERATOR_ROLE,
    rule_properties,
    seed_marker,
)
from arbora.api.invoke.gate_class import (
    BUILT_IN,
    GATE_CLASSES,
    GateClass,
    GateReader,
    GateResolution,
    NoPlan,
    current_gate,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.rule_kinds import (
    RULE_OPERATIONS,
    default_rule,
    is_guarded,
    replaced_rule,
    rule_refusal,
)
from arbora.api.invoke.rule_origin import (
    RuleOrigin,
    origin_properties,
    rule_node_id,
    shown_origin,
)
from arbora.api.ops import _common
from arbora.api.ops.approval_host import approvals_of
from arbora.api.ops.approvals import caller_roles
from arbora.api.ops.engine_calls import engine_send_as_process, governance_record
from arbora.api.registry import (
    AuditClass,
    Composite,
    Confirm,
    Effect,
    Idempotency,
    OpSpec,
    PrincipalRule,
    Verb,
)

SCOPE = "approvals:decide"
_MIN_EXPIRY_MS = 60_000
_MAX_EXPIRY_MS = 24 * 60 * 60 * 1000


#: One class; the key of a pair begins with a bracket and has no rule of its own.
_ACTION_KIND = Field(min_length=1, max_length=256, pattern=r"^[^\[]")


class RuleSetParams(_common.Params):
    action_kind: str = _ACTION_KIND
    required_role: str = Field(min_length=1, max_length=128)
    #: How many people approve; a decision holds one person, so no other number has a way.
    quorum: Literal[1] = 1
    gate_class: GateClass = "production_qa"
    expiry_ms: int = Field(default=_MAX_EXPIRY_MS, ge=_MIN_EXPIRY_MS, le=_MAX_EXPIRY_MS)


class RuleRemoveParams(_common.Params):
    action_kind: str = _ACTION_KIND


class RuleResult(_common.Params):
    value: dict[str, Any]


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
    role: str,
    quorum: int,
    gate_class: str | None,
    expiry_ms: int | None,
) -> bool:
    """Whether a rule asks less than ``existing``, which stands there now."""
    if quorum < (2 if existing.two_person else 1):
        return True
    if set(existing.approver_roles) != {role}:
        return True
    if _looser_class(gate_class, existing.gate_class):
        return True
    return expiry_ms is not None and expiry_ms > existing.expires_in_ms


def _looser_class(new: str | None, held: str) -> bool:
    """Whether ``new`` is a less strict gate class than ``held`` (the closed list, strictest first)."""
    order = [str(name) for name in GATE_CLASSES]
    return new in order and held in order and order.index(new) > order.index(held)


def _standing(
    stored: GateResolution, kind: str, operations: Iterable[Any]
) -> GateResolution | None:
    """What asks a person for ``kind`` now: the stored rule, else arbora's default."""
    if stored.asks:
        return stored
    if not is_guarded(kind, operations):
        return None
    own = default_rule("", kind, operations)
    return BUILT_IN if own is None else replace(BUILT_IN, gate_class=_class_of(own))


def _class_of(rule: tuple[str, Mapping[str, Any]]) -> str:
    return str(rule[1]["approvalGateClass"])


def _subject_of_set(
    params: Mapping[str, Any], stored: Any, known: tuple[Any, ...]
) -> str:
    """The rule that gates a new rule: a loosening asks the one that stands now."""
    kind = str(params["action_kind"])
    new = RuleSetParams.model_validate(dict(params))
    refusal = rule_refusal(kind, new.required_role, known)
    if refusal:
        raise NoPlan(refusal)
    standing = _standing(stored, kind, known)
    if standing and _loosens(standing, new):
        return replaced_rule(kind)
    return "approvals.rules.set"


async def gate_subject(
    op_id: str,
    params: Mapping[str, Any],
    reader: GateReader,
    tenant: str,
    operations: Iterable[Any],
) -> str:
    """The rule that gates this plan: for a loosening the one that stands now.

    Raises:
        NoPlan: no rule can stand for this action, or not with this role.
    """
    kind = str(params.get("action_kind", ""))
    if op_id not in RULE_OPERATIONS or not kind:
        return op_id
    # A rule that cannot be read is not "no rule": the change then waits.
    stored = await current_gate(reader, kind, tenant)
    if op_id == "approvals.rules.remove":
        return replaced_rule(kind)
    return _subject_of_set(params, stored, tuple(operations))


def _loosens(standing: GateResolution, new: RuleSetParams) -> bool:
    return weakens(
        standing,
        role=new.required_role,
        quorum=int(new.quorum),
        gate_class=new.gate_class,
        expiry_ms=new.expiry_ms,
    )


async def _require_can_stand(context: Any, params: Mapping[str, Any]) -> None:
    """The rule covers something, and somebody can approve under it now."""
    kind, role = params["action_kind"], params["required_role"]
    reason = rule_refusal(kind, role, context.operation_services.registry)
    if reason:
        raise OperationRefused("POLICY_DENIED", {"reason": reason})
    missing = await approvals_of(context).missing_step(str(context.caller.tenant), role)
    if missing is not None:
        raise OperationRefused(
            "POLICY_DENIED",
            {
                "reason": "nobody_could_approve_under_this_rule",
                "next_step": "give the role to a person first, then set the rule",
            },
        )


async def handle_rule_set(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Replace one operation's approval rule with the operator's choice."""
    tenant, kind = str(context.caller.tenant), params["action_kind"]
    await _require_rule_authority(context, kind)
    await _require_can_stand(context, params)
    person = str(context.caller.principal)
    properties = rule_properties(
        tenant,
        kind,
        role=params["required_role"],
        quorum=int(params["quorum"]),
        gate_class=params["gate_class"],
        expiry_ms=int(params["expiry_ms"]),
    ) | origin_properties(RuleOrigin.OPERATOR, person, _now_ms())
    await _written(
        context,
        _node(rule_node_id(tenant, kind), properties),
        _node(*seed_marker(tenant, kind)),
    )
    return {
        "value": {
            "rule": properties,
            "changed_by": person,
            "above_every_bypass": True,
        }
    }


def _now_ms() -> int:
    return int(time.time() * 1000)


def _node(node_id: str, properties: Mapping[str, Any]) -> dict[str, Any]:
    return {"op": "add_node", "id": node_id, "properties": dict(properties)}


async def _written(context: Any, *operations: dict[str, Any]) -> None:
    """The rule and the marker of the seed in one engine batch: both land or none."""
    packed = msgpack.packb(list(operations), use_bin_type=True)
    await engine_send_as_process(context, "BatchUpdate", {"operations_msgpack": packed})


async def _operators_rule(context: Any, node_id: str) -> dict[str, Any]:
    """The rule of an operator under ``node_id``; arbora's own can not be taken back."""
    held = await governance_record(context, node_id) or {}
    own = shown_origin(held)["origin"] == RuleOrigin.DEFAULT.value
    if held.get("type") != "ApprovalRule" or own:
        reason = "there is no rule of an operator for this action"
        raise OperationRefused("NOT_FOUND", {"reason": reason})
    return held


def _default_again(
    default: tuple[str, dict[str, Any]] | None, node_id: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The write that ends an operator's rule, and the rule that then stands."""
    if default is None:
        return {"op": "remove_node", "id": node_id}, {}
    return _node(*default), default[1]


async def handle_rule_remove(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Take one operator's rule back; arbora's default stands there from then on."""
    tenant, kind = str(context.caller.tenant), params["action_kind"]
    await _require_rule_authority(context, kind)
    node_id = rule_node_id(tenant, kind)
    held = await _operators_rule(context, node_id)
    person = str(context.caller.principal)
    marker_id, marker = seed_marker(tenant, kind)
    kept = {
        "approvalRuleTakenBack": json.dumps(held, sort_keys=True),
        "approvalRuleTakenBackBy": person,
        "approvalRuleTakenBackAtMs": _now_ms(),
    }
    default = default_rule(tenant, kind, context.operation_services.registry)
    after, rule = _default_again(default, node_id)
    await _written(context, after, _node(marker_id, {**marker, **kept}))
    return {
        "value": {
            "removed": kind,
            "changed_by": person,
            "rule": rule,
            "above_every_bypass": False,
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
        idempotency=Idempotency.KEY_REQUIRED,
        audit=AuditClass.IDENTITY_CHAIN,
        scopes=frozenset({SCOPE}),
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
            "Take an operator's approval rule of one operation back",
            RuleRemoveParams,
            "handle_rule_remove",
            Effect.DESTRUCTIVE,
        ),
    )


specs = operations
