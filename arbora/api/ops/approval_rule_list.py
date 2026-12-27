"""A person reads the approval rules that concern them (ARBORA-OPS-R918.43).

An operator reads every rule. Another person reads those for operations and tools that they
may use themselves, by the same checks as a call of theirs. An agent under the login of a
person reads what that person may use, and no more.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import Field

from arbora.api.invoke.action_class import CALLED_TOOL_OPERATION
from arbora.api.invoke.approval_rules import OPERATOR_ROLE
from arbora.api.invoke.pipeline_authority import base_authority
from arbora.api.invoke.rule_kinds import called_tool, operation_of
from arbora.api.invoke.rule_origin import RuleOrigin, shown_origin
from arbora.api.ops import _common
from arbora.api.ops.approvals import caller_roles
from arbora.api.ops.engine_calls import (
    PROCESS_READ_SCOPE,
    engine_send_as_process,
    node_rows,
)
from arbora.api.registry import Composite, Effect, OpSpec, Verb

logger = logging.getLogger(__name__)
_PAGE = 200


class RuleListParams(_common.Params):
    after: str = Field(default="", max_length=512)
    #: Only the rules of operators, or only arbora's own.
    origin: Literal["", "operator", "default"] = ""


class RuleListResult(_common.Params):
    value: dict[str, Any]


async def _may_use(context: Any, kind: str) -> bool:
    """Whether the caller may call what ``kind`` names."""
    services = context.operation_services
    called = called_tool(kind)
    name = kind if called is None else CALLED_TOOL_OPERATION
    op = operation_of(name, services.registry)
    if op is None or await base_authority(op, context.caller, services) is not None:
        return False
    return called is None or await _may_call(context, op, *called)


async def _may_call(context: Any, op: Any, server: str, tool: str) -> bool:
    """Whether the fleet offers this tool to the caller; without an answer it does not."""
    effect = context.operation_services.fleet_effect
    if effect is None:
        return False
    try:
        await effect(op, {"server": server, "tool": tool}, context.caller)
    except Exception:
        logger.debug("a rule names a tool that is not offered", exc_info=True)
        return False
    return True


def _covers(kind: str, registry: Any) -> str:
    """What the rule covers, in words."""
    called = called_tool(kind)
    if called is not None:
        return f"the tool {called[1]} of the server {called[0]}"
    op = operation_of(kind, registry)
    return "" if op is None else str(op.summary)


def _shown(rule: Mapping[str, Any], registry: Any, *, operator: bool) -> dict[str, Any]:
    kind = str(rule.get("approvalActionKind") or "")
    origin = shown_origin(rule)
    by_operator = origin["origin"] == RuleOrigin.OPERATOR.value
    return {
        "action_kind": kind,
        "covers": _covers(kind, registry),
        "required_role": rule.get("approvalRequiredRole"),
        "quorum": rule.get("approvalQuorum"),
        "gate_class": rule.get("approvalGateClass"),
        # How long a request under the rule stays open; the rule itself has no end.
        "expiry_ms": rule.get("approvalExpiryMs"),
        **origin,
        "above_every_bypass": by_operator,
        "can_take_back": by_operator and operator,
    }


async def handle_rule_list(
    context: Any, params: Mapping[str, Any], op: OpSpec
) -> dict[str, Any]:
    """One page of the stored approval rules that the caller may read."""
    answer = await engine_send_as_process(
        context,
        "GetNodesByLabel",
        {"label": "ApprovalRule", "limit": _PAGE, "after": params["after"] or None},
        scope=PROCESS_READ_SCOPE,
    )
    found = node_rows(answer)
    operator = OPERATOR_ROLE in caller_roles(context.caller)
    registry = context.operation_services.registry
    shown = [_shown(rule, registry, operator=operator) for _, rule in found]
    wanted = [r for r in shown if params["origin"] in ("", r["origin"])]
    rules = [r for r in wanted if operator or await _may_use(context, r["action_kind"])]
    more = found[-1][0] if len(found) == _PAGE else ""
    return {"value": {"rules": rules, "next": more}}


def operations() -> tuple[OpSpec, ...]:
    summary = "List the approval rules, who set them and when"
    return (
        OpSpec(
            id="approvals.rules.list",
            verb=Verb.ASK,
            summary=summary,
            examples=(summary.lower(), "which approval rules did an operator set"),
            params=RuleListParams,
            result=RuleListResult,
            binding=Composite(
                handler="arbora.api.ops.approval_rule_list.handle_rule_list"
            ),
            effect=Effect.READ,
            scopes=frozenset({"approvals:read"}),
        ),
    )


specs = operations
