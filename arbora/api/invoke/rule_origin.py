"""Who wrote an approval rule: arbora's own start, or an operator (ARBORA-OPS-R918.2.1).

A rule of an operator stands above every bypass; a default rule does not. The two can say
the same, so the content does not tell them apart, and the rule carries its origin. Only
the seed writes ``default``. A rule without a readable origin counts as an operator's.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from enum import StrEnum
from typing import Any

__all__ = ["RuleOrigin", "origin_of", "origin_properties", "rule_node_id"]

_PREFIX = "approval-rule:default:"
_ORIGIN = "approvalRuleOrigin"
_SET_BY = "approvalRuleSetBy"


class RuleOrigin(StrEnum):
    """Who wrote a rule."""

    DEFAULT = "default"
    OPERATOR = "operator"


def rule_node_id(tenant: str, op_id: str) -> str:
    return f"{_PREFIX}{tenant}:{op_id}"


def origin_properties(origin: RuleOrigin, person: str = "") -> dict[str, str]:
    """What a rule node says about who wrote it; ``person`` is the operator."""
    if origin is RuleOrigin.DEFAULT:
        return {_ORIGIN: origin.value}
    return {_ORIGIN: origin.value, _SET_BY: person}


async def origin_of(
    send: Callable[[str, dict[str, Any], str], Awaitable[Any]], op_id: str, tenant: str
) -> RuleOrigin:
    """Who wrote the rule of ``op_id``, as the process reads it. A failed read raises."""
    from arbora.api.ops.engine_calls import node_rows

    node = rule_node_id(tenant, op_id)
    answer = await send("GetNodePropertiesBatch", {"node_ids": [node]}, tenant)
    held = dict(node_rows(answer)).get(node)
    said = held.get(_ORIGIN) if isinstance(held, Mapping) else None
    return RuleOrigin.DEFAULT if said == "default" else RuleOrigin.OPERATOR
