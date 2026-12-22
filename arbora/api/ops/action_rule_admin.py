"""A person reads the stored action rules and removes one (ARBORA-OPS-R918.34).

The rules are the ``governance_rule`` nodes that :mod:`arbora.access.action_rules` reads. A
damaged one holds the actions that it may cover until it is gone, so no operation here asks
an action rule. The person confirms the effect of the rule in words, and a rule with another
effect is not removed. A removed rule stays in the store with its full content and with the
person and the time, but nothing applies it. No operation writes a new rule: the rule file
of the deployment does that.
"""

from __future__ import annotations

import time
from collections.abc import Mapping
from typing import Any

import msgpack
from pydantic import Field

from arbora.access.action_rules import (
    RULE_LABEL,
    RULE_SCOPE,
    judged_rows,
    rule_effect,
)
from arbora.api.invoke.approval_rules import OPERATOR_ROLE
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import _common
from arbora.api.ops.approvals import caller_roles
from arbora.api.ops.engine_calls import (
    PROCESS_READ_SCOPE,
    PROCESS_SCOPE,
    engine_send_as_process,
    governance_record,
    node_rows,
)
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

#: The scope of a removed rule: the record stays, and no reader of the rules finds it.
REMOVED_SCOPE = "action_policy_removed"
#: The engine sets these itself and refuses them from a writer.
_BY_THE_ENGINE = frozenset({"tenant", "tx_from", "tx_to"})
_PAGE = 200
_HANDLER = "arbora.api.ops.action_rule_admin."


class ListParams(_common.Params):
    after: str = Field(default="", max_length=512)


class RemoveParams(_common.Params):
    rule_id: str = Field(min_length=1, max_length=512)
    #: The words of ``policy.action_rules.list`` for this rule.
    effect: str = Field(min_length=1, max_length=4096)


class ActionRuleResult(_common.Params):
    value: dict[str, Any]


def _require_operator(context: Any) -> None:
    if OPERATOR_ROLE not in caller_roles(context.caller):
        raise OperationRefused(
            "POLICY_DENIED",
            {
                "reason": "the stored action rules need the operator role",
                "approver_roles": [OPERATOR_ROLE],
            },
        )


async def handle_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """One page of the stored rules, the damaged ones included."""
    _require_operator(context)
    answer = await engine_send_as_process(
        context,
        "GetNodesByLabel",
        {"label": RULE_LABEL, "limit": _PAGE, "after": params["after"] or None},
        scope=PROCESS_READ_SCOPE,
    )
    found = node_rows(answer)
    rows = [
        {**row, "id": node_id}
        for node_id, row in found
        if row.get("scope") == RULE_SCOPE
    ]
    damaged = {rule.rule_id for rule in judged_rows(rows).damaged}
    rules = [
        {
            "rule_id": row["id"],
            "state": "damaged" if row["id"] in damaged else "sound",
            "effect": rule_effect(row),
        }
        for row in rows
    ]
    more = found[-1][0] if len(found) == _PAGE else ""
    return {"value": {"rules": rules, "next": more}}


async def handle_remove(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """Take one rule out of force and keep it as a record."""
    _require_operator(context)
    rule_id = params["rule_id"]
    # The process reads in the caller's tenant, so a rule of another one is absent.
    held = await governance_record(context, rule_id) or {}
    if (
        RULE_LABEL not in (held.get("type"), held.get("node_type"))
        or held.get("scope") != RULE_SCOPE
    ):
        raise OperationRefused("NOT_FOUND", {"reason": "there is no such action rule"})
    if rule_effect({**held, "id": rule_id}) != params["effect"]:
        raise OperationRefused(
            "REVISION_CONFLICT",
            {"reason": "the rule has another effect now; list the rules again"},
        )
    record = {
        **{name: value for name, value in held.items() if name not in _BY_THE_ENGINE},
        "scope": REMOVED_SCOPE,
        "removed_by": str(context.caller.principal),
        "removed_at_ms": int(time.time() * 1000),
    }
    await engine_send_as_process(
        context,
        "AddNode",
        {
            "node_id": rule_id,
            "properties_msgpack": msgpack.packb(record, use_bin_type=True),
        },
    )
    return {"value": {"removed": rule_id, "effect": params["effect"], "record": record}}


def _op(op_id: str, summary: str, handler: str, **kwargs: Any) -> OpSpec:
    return OpSpec(
        id=op_id,
        summary=summary,
        examples=(summary.lower(),),
        result=ActionRuleResult,
        binding=Composite(handler=_HANDLER + handler),
        executor=Executor.SERVICE,
        subject=SubjectRef(source=SubjectSource.CALLER_TENANT),
        principals=PrincipalRule.HUMAN_UNDELEGATED,
        **kwargs,
    )


def operations() -> tuple[OpSpec, ...]:
    return (
        _op(
            "policy.action_rules.list",
            "List the stored action rules and the damaged ones among them",
            "handle_list",
            verb=Verb.ASK,
            params=ListParams,
            effect=Effect.READ,
            scopes=frozenset({"approvals:read"}),
            executor_scopes=frozenset({PROCESS_READ_SCOPE}),
        ),
        _op(
            "policy.action_rules.remove",
            "Remove one stored action rule",
            "handle_remove",
            verb=Verb.ACT,
            params=RemoveParams,
            effect=Effect.DESTRUCTIVE,
            scopes=frozenset({"approvals:decide"}),
            executor_scopes=frozenset({PROCESS_SCOPE}),
            idempotency=Idempotency.KEY_REQUIRED,
            audit=AuditClass.IDENTITY_CHAIN,
            confirm=Confirm.PLAN,
        ),
    )


specs = operations
