"""Default approval rules seeded on the first start of a tenant (ARBORA-OPS-R918.8).

The engine answers which gate an operation needs from the ``ApprovalRule`` nodes of the
tenant graph, and a new store holds none, so every destructive, admin and money plan
would be refused for ever. The first start seeds these rules once:

* a destructive or admin operation needs one human operator of the tenant to approve;
* an operation that moves money needs one human who did not propose it.

The seed is idempotent and never overwrites an operator's own policy. A marker node is
created before anything else is read: only the start that creates the marker seeds, so
a rule an operator later changes or removes stays as they left it. An operation that
already has an operator's rule is skipped, and every rule is a create-if-absent write.
Arbora keeps no table of its own: the rules are graph nodes the operator edits.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Any

from arbora.api.domain.finance.money_operations import MONEY_OPERATIONS

__all__ = [
    "OPERATOR_ROLE",
    "default_rules",
    "rule_node_id",
    "seed_default_rules",
]

logger = logging.getLogger(__name__)

#: The role a human operator of the tenant holds; the default rules name it.
OPERATOR_ROLE = "operator"
_EXPIRY_MS = 24 * 60 * 60 * 1000
_PREFIX = "approval-rule:default:"

#: ``send(method, params)`` reaches the tenant graph as the process principal.
Send = Callable[[str, dict[str, Any]], Awaitable[Any]]


def rule_node_id(tenant: str, op_id: str) -> str:
    return f"{_PREFIX}{tenant}:{op_id}"


def _gated(op: Any) -> str | None:
    """The gate class an operation's default rule carries, or ``None`` for no rule."""
    if op.id in MONEY_OPERATIONS:
        return "money_movement"
    effect = getattr(op.effect, "value", op.effect)
    return "production_qa" if effect in {"destructive", "admin"} else None


def default_rules(
    tenant: str, operations: Iterable[Any]
) -> list[tuple[str, dict[str, Any]]]:
    """One ``(node id, properties)`` rule per gated operation, sorted by id."""
    rules = []
    for op in operations:
        gate_class = _gated(op)
        if gate_class is None:
            continue
        rules.append(
            (
                rule_node_id(tenant, op.id),
                {
                    "type": "ApprovalRule",
                    "node_type": "ApprovalRule",
                    "tenant": tenant,
                    "approvalActionKind": op.id,
                    "approvalRequiredRole": OPERATOR_ROLE,
                    "approvalQuorum": 1,
                    "approvalGateClass": gate_class,
                    "approvalExpiryMs": _EXPIRY_MS,
                },
            )
        )
    return sorted(rules, key=lambda rule: rule[0])


def _pack(properties: Mapping[str, Any]) -> bytes:
    import msgpack

    return msgpack.packb(dict(properties), use_bin_type=True)


async def _has_operator_rule(send: Send, op_id: str) -> bool:
    """Whether the graph already answers a gate for the operation (the operator's own)."""
    try:
        answer = await send("ApprovalGateResolve", {"request": {"operation": op_id}})
    except Exception:
        logger.debug("approval gate question unavailable", exc_info=True)
        return False
    return isinstance(answer, Mapping) and answer.get("gate") not in (
        None,
        "unresolved",
    )


async def _seeded(send: Send, tenant: str) -> bool:
    from arbora.api.ops.engine_calls import node_rows

    marker = f"approval-rules-seeded:{tenant}"
    answer = await send("GetNodePropertiesBatch", {"node_ids": [marker]})
    return any(found == marker and props for found, props in node_rows(answer))


async def seed_default_rules(
    send: Send, tenant: str, operations: Iterable[Any]
) -> dict[str, Any]:
    """Seed the default rules once; answer what was written and what was left alone.

    The marker is written last, so a start that stopped half way seeds the rest on the
    next one (each rule is a create-if-absent write), and a tenant that holds the marker
    is never touched again, whatever the operator did to its rules.
    """
    if await _seeded(send, tenant):
        return {"seeded": False, "written": 0, "kept": 0}
    written = kept = 0
    for node_id, properties in default_rules(tenant, operations):
        if await _has_operator_rule(send, properties["approvalActionKind"]):
            kept += 1
            continue
        created = await send(
            "CreateNodeIfAbsent",
            {"node_id": node_id, "properties_msgpack": _pack(properties)},
        )
        written += 1 if created is True else 0
    await send(
        "CreateNodeIfAbsent",
        {
            "node_id": f"approval-rules-seeded:{tenant}",
            "properties_msgpack": _pack(
                {
                    "type": "ApprovalRulesSeed",
                    "node_type": "ApprovalRulesSeed",
                    "tenant": tenant,
                }
            ),
        },
    )
    return {"seeded": True, "written": written, "kept": kept}
