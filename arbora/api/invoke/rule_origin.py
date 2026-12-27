"""Who wrote an approval rule: arbora's own start, or an operator (ARBORA-OPS-R918.2.1).

A rule of an operator stands above every bypass; a default rule does not. The two can say
the same, so the content does not tell them apart, and the rule carries its origin. Only
the seed writes ``default``. A rule without a readable origin counts as an operator's.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from enum import StrEnum
from typing import Any

__all__ = [
    "RuleOrigin",
    "origin_of",
    "origin_properties",
    "rule_node_id",
    "shown_origin",
]

_PREFIX = "approval-rule:default:"
_ORIGIN = "approvalRuleOrigin"
_SET_BY = "approvalRuleSetBy"
_SET_AT = "approvalRuleSetAtMs"


class RuleOrigin(StrEnum):
    """Who wrote a rule."""

    DEFAULT = "default"
    OPERATOR = "operator"


def rule_node_id(tenant: str, op_id: str) -> str:
    return f"{_PREFIX}{tenant}:{op_id}"


def origin_properties(
    origin: RuleOrigin, person: str = "", at_ms: int = 0
) -> dict[str, Any]:
    """What a rule node says about who wrote it; ``person`` is the operator."""
    if origin is RuleOrigin.DEFAULT:
        return {_ORIGIN: origin.value}
    return {_ORIGIN: origin.value, _SET_BY: person, _SET_AT: at_ms}


def shown_origin(rule: Mapping[str, Any]) -> dict[str, Any]:
    """The origin of a rule node, who set it and when, as a person reads it."""
    origin = _said(rule)
    if origin is RuleOrigin.DEFAULT:
        return {"origin": origin.value, "set_by": "", "set_at_ms": None}
    return {
        "origin": origin.value,
        "set_by": str(rule.get(_SET_BY) or ""),
        "set_at_ms": rule.get(_SET_AT),
    }


def _said(rule: Any) -> RuleOrigin:
    said = rule.get(_ORIGIN) if isinstance(rule, Mapping) else None
    return RuleOrigin.DEFAULT if said == "default" else RuleOrigin.OPERATOR


async def origin_of(
    send: Callable[[str, dict[str, Any], str], Awaitable[Any]], op_id: str, tenant: str
) -> RuleOrigin:
    """Who wrote the rule of ``op_id``, as the process reads it. A failed read raises."""
    from arbora.api.ops.engine_calls import node_rows

    node = rule_node_id(tenant, op_id)
    answer = await send("GetNodePropertiesBatch", {"node_ids": [node]}, tenant)
    return _said(dict(node_rows(answer)).get(node))
