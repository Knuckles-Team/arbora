"""A person changes an approval rule through this operation (ARBORA-OPS-R918.10).

Approval rules are ``ApprovalRule`` nodes the engine reads to decide who approves an
operation, and the engine lets only its System identity write one (MEDULLA-IDENTITY-R760.8):
a person or an agent cannot create, change or remove one through a generic graph write. So
a rule changes here. The caller is an undelegated human who holds the ``operator`` role or
a role the operation's current rule names; the write is made with the process identity
after that check. ``approvals.rules.set`` replaces the operation's rule and
``approvals.rules.remove`` removes it, so the operation falls back to the strict default
gate. Both mark the operation as handled by the seed, so the seed never writes its default
beside an operator's choice or back over a removal.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

import msgpack
from pydantic import Field

from arbora.api.invoke.approval_rules import (
    OPERATOR_ROLE,
    rule_node_id,
    rule_properties,
    seed_marker,
)
from arbora.api.invoke.gate_class import GateClass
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


async def _current_roles(context: Any, action_kind: str) -> frozenset[str]:
    """The role the operation's stored rule names; none when it has no rule."""
    node_id = rule_node_id(str(context.caller.tenant), action_kind)
    answer = await engine_send(
        context, "GetNodePropertiesBatch", {"node_ids": [node_id]}
    )
    for found, props in node_rows(answer):
        role = props.get("approvalRequiredRole")
        if found == node_id and props.get("type") == "ApprovalRule" and role:
            return frozenset({str(role)})
    return frozenset()


async def _require_rule_authority(context: Any, action_kind: str) -> None:
    """The operator role, or a role the operation's own rule names, may change its rule."""
    held = caller_roles(context.caller)
    allowed = {OPERATOR_ROLE} | set(await _current_roles(context, action_kind))
    if not held & allowed:
        raise OperationRefused(
            "POLICY_DENIED",
            {
                "reason": "changing an approval rule needs the operator role or a role "
                "the operation's current rule names",
                "approver_roles": sorted(allowed),
            },
        )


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
    )
    await engine_send_as_process(
        context,
        "AddNode",
        {
            "node_id": rule_node_id(tenant, params["action_kind"]),
            "properties_msgpack": _pack(properties),
        },
    )
    await _mark_handled(context, tenant, params["action_kind"])
    return {"value": {"rule": properties, "changed_by": str(context.caller.principal)}}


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
