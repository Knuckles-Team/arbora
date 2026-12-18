"""Default approval rules seeded on the first start of a tenant (ARBORA-OPS-R918.8).

The engine answers which gate an operation needs from the ``ApprovalRule`` nodes of the
tenant graph, and a new store holds none, so every destructive, admin and money plan
would be refused for ever. The first start seeds these rules once:

* a destructive or admin operation needs one human operator of the tenant to approve;
* an operation that moves money needs one human who did not propose it.

The seed is idempotent and never overwrites an operator's own policy. It records each
operation it has handled in a marker node of its own (``approval-rule-seeded``): a
rule an operator later changes or removes stays as they left it, and a gated operation
a later arbora version adds has no marker, so the next start seeds it. An operation that
already has an operator's rule is marked and left alone, and every write is a
create-if-absent. A read that fails stops the seed before any marker for the rest is
written, loudly, and the next start retries. The same seed runs for any tenant the
first time its gate is read, so a tenant created later is seeded too. Arbora keeps no
table of its own: the rules are graph nodes the operator edits.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from typing import Any

from arbora.api.domain.finance.money_operations import MONEY_OPERATIONS
from arbora.observability.boot_phases import boot_mark

__all__ = [
    "OPERATOR_ROLE",
    "default_rules",
    "rule_node_id",
    "rule_properties",
    "seed_marker",
    "SeedUnavailable",
    "seed_default_rules",
    "tenant_seeder",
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


def rule_properties(
    tenant: str,
    op_id: str,
    *,
    role: str,
    quorum: int,
    gate_class: str,
    expiry_ms: int,
) -> dict[str, Any]:
    """The properties of one ``ApprovalRule`` node (the one shape seed and operator share)."""
    return {
        "type": "ApprovalRule",
        "node_type": "ApprovalRule",
        "tenant": tenant,
        "approvalActionKind": op_id,
        "approvalRequiredRole": role,
        "approvalQuorum": quorum,
        "approvalGateClass": gate_class,
        "approvalExpiryMs": expiry_ms,
    }


def seed_marker(tenant: str, op_id: str) -> tuple[str, dict[str, Any]]:
    """The marker node that says the seed has handled one operation for one tenant."""
    return _marker_id(tenant, op_id), {
        "type": "ApprovalRuleSeed",
        "node_type": "ApprovalRuleSeed",
        "tenant": tenant,
    }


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
                rule_properties(
                    tenant,
                    op.id,
                    role=OPERATOR_ROLE,
                    quorum=1,
                    gate_class=gate_class,
                    expiry_ms=_EXPIRY_MS,
                ),
            )
        )
    return sorted(rules, key=lambda rule: rule[0])


def _pack(properties: Mapping[str, Any]) -> bytes:
    import msgpack

    return msgpack.packb(dict(properties), use_bin_type=True)


class SeedUnavailable(RuntimeError):
    """The engine could not answer a question the seed needs; nothing more is marked."""


def _marker_id(tenant: str, op_id: str) -> str:
    return f"approval-rule-seeded:{tenant}:{op_id}"


async def _has_operator_rule(send: Send, op_id: str) -> bool:
    """Whether the graph already answers a gate for the operation (the operator's own).

    A failed read is not "no rule": it raises, so the seed never writes a default beside a
    rule it could not see.
    """
    try:
        answer = await send("ApprovalGateResolve", {"request": {"operation": op_id}})
    except Exception as error:
        raise SeedUnavailable(f"the gate question for {op_id} failed") from error
    return isinstance(answer, Mapping) and answer.get("gate") not in (
        None,
        "unresolved",
    )


async def _marked(send: Send, markers: list[str]) -> set[str]:
    from arbora.api.ops.engine_calls import node_rows

    try:
        answer = await send("GetNodePropertiesBatch", {"node_ids": markers})
    except Exception as error:
        raise SeedUnavailable("the seed markers could not be read") from error
    return {found for found, props in node_rows(answer) if found in markers and props}


async def _create(send: Send, node_id: str, properties: Mapping[str, Any]) -> bool:
    answer = await send(
        "CreateNodeIfAbsent",
        {"node_id": node_id, "properties_msgpack": _pack(properties)},
    )
    return answer is True


async def _seed_one(
    send: Send, tenant: str, node_id: str, properties: dict[str, Any]
) -> bool:
    """Seed one operation: its rule unless the graph answers for it, then its marker."""
    op_id = properties["approvalActionKind"]
    wrote = False
    if not await _has_operator_rule(send, op_id):
        wrote = await _create(send, node_id, properties)
    marker_id, marker = seed_marker(tenant, op_id)
    await _create(send, marker_id, marker)
    return wrote


async def seed_default_rules(
    send: Send, tenant: str, operations: Iterable[Any]
) -> dict[str, Any]:
    """Seed the default rule of each gated operation not yet handled for the tenant.

    Answers what was written, kept (the operator's own rule answers) and already handled.
    An operation with a marker is never touched again, whatever the operator did to its
    rule. A failed read stops the seed and is logged as an error; what was marked stays.
    """
    rules = default_rules(tenant, operations)
    boot_mark(f"approval_seed_rules_{len(rules)}")
    done = await _marked(
        send, [_marker_id(tenant, r[1]["approvalActionKind"]) for r in rules]
    )
    boot_mark(f"approval_seed_marked_{len(done)}")
    written = kept = 0
    for node_id, properties in rules:
        if _marker_id(tenant, properties["approvalActionKind"]) in done:
            continue
        try:
            wrote = await _seed_one(send, tenant, node_id, properties)
        except SeedUnavailable:
            logger.exception("approval rule seed stopped for tenant %s", tenant)
            return {"seeded": False, "written": written, "kept": kept, "retry": True}
        written += wrote
        kept += not wrote
    return {"seeded": True, "written": written, "kept": kept, "retry": False}


def tenant_seeder(
    send: Callable[[str, dict[str, Any], str], Awaitable[Any]],
    operations: Iterable[Any],
) -> Callable[[str], Awaitable[None]]:
    """``seed(tenant)``: seed a tenant once per process, the first time its gate is read.

    A tenant graph is created by whoever first uses the tenant, not by a start of this
    process, so the seed cannot run only for the start-up tenant. The seed is attempted
    once per tenant: a seed that stops is logged as an error and not repeated before every
    later gate question, so a failure never hides behind a retry loop and a gate question
    never waits on the seed again. Without the seed the strict default gate applies; the
    next start of this process retries it.
    """
    ops = tuple(operations)
    attempted: set[str] = set()
    locks: dict[str, asyncio.Lock] = {}

    async def seed(tenant: str) -> None:
        if tenant in attempted:
            return
        async with locks.setdefault(tenant, asyncio.Lock()):
            if tenant in attempted:
                return
            attempted.add(tenant)

            async def bound(method: str, params: dict[str, Any]) -> Any:
                return await send(method, params, tenant)

            await seed_default_rules(bound, tenant, ops)

    return seed
