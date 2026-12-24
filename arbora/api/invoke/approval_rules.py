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
import math
import time
from collections.abc import Awaitable, Callable, Iterable, Iterator, Mapping
from types import MappingProxyType
from typing import Any

from arbora.api.domain.finance.money_operations import MONEY_OPERATIONS
from arbora.api.invoke.hidden_removals import may_remove, removal_class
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


def _kinds(op: Any) -> Iterator[tuple[str, str]]:
    """The action classes of an operation that need a rule, each with its gate class."""
    own = _gated(op)
    if own is not None:
        yield op.id, own
    elif may_remove(op.id):
        yield removal_class(op.id), "production_qa"


def default_rules(
    tenant: str, operations: Iterable[Any]
) -> list[tuple[str, dict[str, Any]]]:
    """One ``(node id, properties)`` rule per gated operation, sorted by id."""
    rules = [
        (
            rule_node_id(tenant, kind),
            rule_properties(
                tenant,
                kind,
                role=OPERATOR_ROLE,
                quorum=1,
                gate_class=gate_class,
                expiry_ms=_EXPIRY_MS,
            ),
        )
        for op in operations
        for kind, gate_class in _kinds(op)
    ]
    return sorted(rules, key=lambda rule: rule[0])


def _pack(value: list[dict[str, Any]]) -> bytes:
    import msgpack

    return msgpack.packb(value, use_bin_type=True)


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


def _add_node(node_id: str, properties: Mapping[str, Any]) -> dict[str, Any]:
    return {"op": "add_node", "id": node_id, "properties": dict(properties)}


async def _write_batch(send: Send, operations: list[dict[str, Any]]) -> None:
    """Commit every operation in ONE engine transaction: all land or none do."""
    if not operations:
        return
    try:
        await send("BatchUpdate", {"operations_msgpack": _pack(operations)})
    except Exception as error:
        raise SeedUnavailable("the seed batch could not be written") from error


async def _kept_ops(send: Send, op_ids: list[str]) -> set[str]:
    """The operations whose gate the graph already answers (the operator's own rule)."""
    answers = await asyncio.gather(
        *(_has_operator_rule(send, op) for op in op_ids), return_exceptions=True
    )
    for answer in answers:
        if isinstance(answer, BaseException):
            raise answer
    return {op for op, kept in zip(op_ids, answers, strict=True) if kept}


async def seed_default_rules(
    send: Send, tenant: str, operations: Iterable[Any]
) -> dict[str, Any]:
    """Seed the default rule of each gated operation not yet handled for the tenant.

    Answers what was written, kept (the operator's own rule answers) and already handled.
    An operation with a marker is never touched again, whatever the operator did to its
    rule. Every rule and marker of the seed is written in ONE engine batch, so a seed
    never lands in part; a failed read or write stops the seed, is logged as an error and
    marks nothing.
    """
    rules = default_rules(tenant, operations)
    boot_mark(f"approval_seed_rules_{len(rules)}")
    done = await _marked(
        send, [_marker_id(tenant, r[1]["approvalActionKind"]) for r in rules]
    )
    boot_mark(f"approval_seed_marked_{len(done)}")
    todo = [
        rule
        for rule in rules
        if _marker_id(tenant, rule[1]["approvalActionKind"]) not in done
    ]
    try:
        kept_ops = await _kept_ops(send, [r[1]["approvalActionKind"] for r in todo])
        operations_batch = []
        for node_id, properties in todo:
            op_id = properties["approvalActionKind"]
            if op_id not in kept_ops:
                operations_batch.append(_add_node(node_id, properties))
            operations_batch.append(_add_node(*seed_marker(tenant, op_id)))
        await _write_batch(send, operations_batch)
    except SeedUnavailable:
        logger.exception("approval rule seed stopped for tenant %s", tenant)
        return {"seeded": False, "written": 0, "kept": 0, "retry": True}
    return {
        "seeded": True,
        "written": len(todo) - len(kept_ops),
        "kept": len(kept_ops),
        "retry": False,
    }


#: The pause after a seed that stopped.
SEED_PAUSE_S = 60.0
_PAUSE_AFTER = MappingProxyType({True: math.inf, False: SEED_PAUSE_S})


def tenant_seeder(
    send: Callable[[str, dict[str, Any], str], Awaitable[Any]],
    operations: Iterable[Any],
    clock: Callable[[], float] = time.monotonic,
) -> Callable[[str], Awaitable[None]]:
    """``seed(tenant)``: seed a tenant once per process, the first time its gate is read.

    A tenant graph is created by whoever first uses the tenant, not by a start of this
    process, so the seed cannot run only for the start-up tenant. The seed is attempted
    again only after ``SEED_PAUSE_S``: a seed that stops is logged as an error and not
    repeated before every later gate question. Without the seed the strict default gate
    applies.
    """
    ops = tuple(operations)
    #: When the seed of a tenant may run again; never after one that succeeded.
    next_at: dict[str, float] = {}
    locks: dict[str, asyncio.Lock] = {}

    async def seed(tenant: str) -> None:
        if clock() < next_at.get(tenant, 0.0):
            return
        async with locks.setdefault(tenant, asyncio.Lock()):
            if clock() < next_at.get(tenant, 0.0):
                return
            next_at[tenant] = clock() + SEED_PAUSE_S

            async def bound(method: str, params: dict[str, Any]) -> Any:
                return await send(method, params, tenant)

            done = await seed_default_rules(bound, tenant, ops)
            next_at[tenant] = _PAUSE_AFTER[done["seeded"]] + clock()

    return seed
