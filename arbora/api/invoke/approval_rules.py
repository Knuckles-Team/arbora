"""Approval rules and their seed, as explicit machines (ARBORA-OPS-R918.8, R992, R992.2).

The engine answers which gate an operation needs from the ``ApprovalRule`` nodes of the
tenant graph, and a new store holds none, so every destructive, admin and money plan
would be refused for ever. The first gate read of a tenant seeds these rules once:

* a destructive or admin operation needs one human operator of the tenant to approve;
* an operation that moves money needs one human who did not propose it.

The state of one rule is data on its node, the field ``rule_state`` (R992): ``Unseeded``
is the absence of the node, ``SeededDefault`` is the seed's rule, ``OperatorRule`` is an
operator's choice and ``Stripped`` is an operator's removal, kept as a node so the seed
never writes again. :func:`transition` decides every edge of that machine. A stripped node
names its operation under ``ruleActionKind`` and leaves ``approvalActionKind`` blank, which
the engine reads as no rule, so the strict default gate applies.

The seed of one tenant is its own machine (R992.2, :func:`seed_transition`): its state is
held per tenant in one lock-guarded table and stored on the tenant's seed node, so a stop
has a name and survives a look at the graph. A seed that stops is logged as an error and
not repeated before the next start; without it the strict default gate applies. Arbora
keeps no table of rules: the rules are graph nodes the operator edits.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Iterable, Mapping
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from arbora.api.domain.finance.money_operations import MONEY_OPERATIONS

__all__ = [
    "OPERATOR_ROLE",
    "RULE_EDGES",
    "SEED_EDGES",
    "ApprovalRuleStateInvalid",
    "ApprovalRuleTransitionIllegal",
    "RuleEvent",
    "RuleState",
    "SeedEvent",
    "SeedState",
    "SeedUnavailable",
    "TenantSeedTransitionIllegal",
    "TenantSeeder",
    "default_rules",
    "rule_node_id",
    "rule_properties",
    "rule_state_of",
    "seed_default_rules",
    "seed_node_id",
    "seed_transition",
    "stripped_properties",
    "tenant_seeder",
    "transition",
]

logger = logging.getLogger(__name__)

#: The role a human operator of the tenant holds; the default rules name it.
OPERATOR_ROLE = "operator"
_EXPIRY_MS = 24 * 60 * 60 * 1000
_PREFIX = "approval-rule:default:"

#: ``send(method, params)`` reaches the tenant graph as the process principal.
Send = Callable[[str, dict[str, Any]], Awaitable[Any]]


class RuleState(StrEnum):
    """The stored state of one rule of one tenant; none is terminal (R992)."""

    UNSEEDED = "Unseeded"
    SEEDED_DEFAULT = "SeededDefault"
    OPERATOR_RULE = "OperatorRule"
    STRIPPED = "Stripped"


class RuleEvent(StrEnum):
    SEED = "seed"
    SET = "set"
    REMOVE = "remove"


_R, _E = RuleState, RuleEvent
#: The eight legal edges of the rule machine. ``set`` and ``remove`` also need the
#: operator role, and a weakening the approval of R992.1; both are decided by the handler.
RULE_EDGES: Mapping[tuple[RuleState, RuleEvent], RuleState] = MappingProxyType(
    {
        (_R.UNSEEDED, _E.SEED): _R.SEEDED_DEFAULT,
        (_R.UNSEEDED, _E.SET): _R.OPERATOR_RULE,
        (_R.UNSEEDED, _E.REMOVE): _R.STRIPPED,
        (_R.SEEDED_DEFAULT, _E.SET): _R.OPERATOR_RULE,
        (_R.SEEDED_DEFAULT, _E.REMOVE): _R.STRIPPED,
        (_R.OPERATOR_RULE, _E.SET): _R.OPERATOR_RULE,
        (_R.OPERATOR_RULE, _E.REMOVE): _R.STRIPPED,
        (_R.STRIPPED, _E.SET): _R.OPERATOR_RULE,
    }
)


class ApprovalRuleTransitionIllegal(RuntimeError):
    """An event fired in a state with no edge for it; the rule does not change."""

    code = "APPROVAL_RULE_TRANSITION_ILLEGAL"
    machine = "approval_rule"

    def __init__(self, state: RuleState, event: RuleEvent) -> None:
        super().__init__(f"{self.code}: {state} --{event}-->")
        self.from_state = state
        self.event = event


def transition(state: RuleState, event: RuleEvent) -> RuleState:
    """The one function that decides every approval rule edge."""
    target = RULE_EDGES.get((state, event))
    if target is None:
        raise ApprovalRuleTransitionIllegal(state, event)
    return target


class SeedState(StrEnum):
    """The state of the default-rule seed of one tenant (R992.2)."""

    NOT_ATTEMPTED = "NotAttempted"
    SEEDING = "Seeding"
    SEEDED = "Seeded"
    STOPPED = "Stopped"


class SeedEvent(StrEnum):
    FIRST_GATE_READ = "first_gate_read"
    ALL_HANDLED = "all_handled"
    READ_FAILED = "read_failed"
    PROCESS_RESTART = "process_restart"


_S, _V = SeedState, SeedEvent
#: The five legal edges of the tenant seed machine. ``Seeded`` is terminal for one run.
SEED_EDGES: Mapping[tuple[SeedState, SeedEvent], SeedState] = MappingProxyType(
    {
        (_S.NOT_ATTEMPTED, _V.FIRST_GATE_READ): _S.SEEDING,
        (_S.SEEDING, _V.ALL_HANDLED): _S.SEEDED,
        (_S.SEEDING, _V.READ_FAILED): _S.STOPPED,
        (_S.STOPPED, _V.PROCESS_RESTART): _S.NOT_ATTEMPTED,
        (_S.SEEDED, _V.PROCESS_RESTART): _S.NOT_ATTEMPTED,
    }
)


class TenantSeedTransitionIllegal(RuntimeError):
    """An event fired in a seed state with no edge for it; the seed does not change."""

    code = "TENANT_SEED_TRANSITION_ILLEGAL"
    machine = "tenant_seed"

    def __init__(self, state: SeedState, event: SeedEvent) -> None:
        super().__init__(f"{self.code}: {state} --{event}-->")
        self.from_state = state
        self.event = event


def seed_transition(state: SeedState, event: SeedEvent) -> SeedState:
    """The one function that decides every tenant seed edge."""
    target = SEED_EDGES.get((state, event))
    if target is None:
        raise TenantSeedTransitionIllegal(state, event)
    return target


def rule_node_id(tenant: str, op_id: str) -> str:
    return f"{_PREFIX}{tenant}:{op_id}"


def seed_node_id(tenant: str) -> str:
    """The node that stores the seed state of one tenant."""
    return f"approval-seed:{tenant}"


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
    state: RuleState,
) -> dict[str, Any]:
    """The properties of one ``ApprovalRule`` node (the one shape seed and operator share)."""
    return {
        "type": "ApprovalRule",
        "node_type": "ApprovalRule",
        "tenant": tenant,
        "ruleActionKind": op_id,
        "approvalActionKind": op_id,
        "approvalRequiredRole": role,
        "approvalQuorum": quorum,
        "approvalGateClass": gate_class,
        "approvalExpiryMs": expiry_ms,
        "rule_state": state.value,
    }


def stripped_properties(tenant: str, op_id: str) -> dict[str, Any]:
    """The node of a removed rule: no operation for the engine to read, the state kept."""
    return {
        "type": "ApprovalRule",
        "node_type": "ApprovalRule",
        "tenant": tenant,
        "ruleActionKind": op_id,
        "approvalActionKind": "",
        "rule_state": RuleState.STRIPPED.value,
    }


def rule_state_of(node: Mapping[str, Any] | None, tenant: str) -> RuleState:
    """The machine state a stored node holds.

    An absent node, or one stamped for another tenant, is ``Unseeded``. A rule node of the
    tenant that names no valid state is refused with ``ApprovalRuleStateInvalid``: there is
    no read path for a node written before the state existed.
    """
    if not node or node.get("tenant") != tenant:
        return RuleState.UNSEEDED
    try:
        return RuleState(node.get("rule_state"))
    except ValueError:
        raise ApprovalRuleStateInvalid(str(node.get("rule_state"))) from None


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
                    state=transition(RuleState.UNSEEDED, RuleEvent.SEED),
                ),
            )
        )
    return sorted(rules, key=lambda rule: rule[0])


def _pack(properties: Mapping[str, Any]) -> bytes:
    import msgpack

    return msgpack.packb(dict(properties), use_bin_type=True)


class SeedUnavailable(RuntimeError):
    """The engine could not answer a question the seed needs; nothing more is written."""


class ApprovalRuleStateInvalid(SeedUnavailable):
    """A rule node holds no valid ``rule_state``; the rule is neither read nor rewritten."""

    code = "APPROVAL_RULE_STATE_INVALID"

    def __init__(self, stored: str) -> None:
        super().__init__(f"{self.code}: the stored rule state is {stored!r}")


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


async def _read_nodes(send: Send, node_ids: list[str]) -> dict[str, Mapping[str, Any]]:
    from arbora.api.ops.engine_calls import node_rows

    try:
        answer = await send("GetNodePropertiesBatch", {"node_ids": node_ids})
    except Exception as error:
        raise SeedUnavailable("the seed state could not be read") from error
    return {found: props for found, props in node_rows(answer) if props}


async def _create(send: Send, node_id: str, properties: Mapping[str, Any]) -> bool:
    answer = await send(
        "CreateNodeIfAbsent",
        {"node_id": node_id, "properties_msgpack": _pack(properties)},
    )
    return answer is True


async def _seed_one(send: Send, node_id: str, properties: dict[str, Any]) -> bool:
    """Seed one operation unless the graph already answers for it; whether it wrote."""
    if await _has_operator_rule(send, properties["approvalActionKind"]):
        return False
    return await _create(send, node_id, properties)


async def seed_default_rules(
    send: Send, tenant: str, operations: Iterable[Any]
) -> dict[str, Any]:
    """Seed the default rule of each gated operation in state ``Unseeded`` for the tenant.

    Answers what was written and kept (the operator's own rule answers). A rule with a
    node, in any state, is never touched again, so an operator's removal is never undone.
    A failed read stops the seed and is logged as an error; what was written stays.
    """
    rules = default_rules(tenant, operations)
    written = kept = 0
    try:
        held = await _read_nodes(send, [node_id for node_id, _ in rules])
        for node_id, properties in rules:
            if rule_state_of(held.get(node_id), tenant) is not RuleState.UNSEEDED:
                continue
            wrote = await _seed_one(send, node_id, properties)
            written += wrote
            kept += not wrote
    except SeedUnavailable:
        logger.exception("approval rule seed stopped for tenant %s", tenant)
        return {"seeded": False, "written": written, "kept": kept, "retry": True}
    return {"seeded": True, "written": written, "kept": kept, "retry": False}


class TenantSeeder:
    """``seed(tenant)``: seed a tenant once per process, the first time its gate is read.

    A tenant graph is created by whoever first uses the tenant, not by a start of this
    process, so the seed cannot run only for the start-up tenant. The state of each tenant
    is one entry of one lock-guarded table and is stored on the tenant's seed node. A seed
    that stops is logged as an error and not repeated before every later gate question, so
    a failure never hides behind a retry loop and a gate question never waits on the seed
    again. Without the seed the strict default gate applies; the next start retries it.
    """

    def __init__(
        self,
        send: Callable[[str, dict[str, Any], str], Awaitable[Any]],
        operations: Iterable[Any],
    ) -> None:
        self._send = send
        self._operations = tuple(operations)
        self._states: dict[str, SeedState] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def state(self, tenant: str) -> SeedState:
        """The seed state of one tenant in this run."""
        return self._states.get(tenant, SeedState.NOT_ATTEMPTED)

    async def __call__(self, tenant: str) -> None:
        if self.state(tenant) in (SeedState.SEEDED, SeedState.STOPPED):
            return
        async with self._locks.setdefault(tenant, asyncio.Lock()):
            if self.state(tenant) in (SeedState.SEEDED, SeedState.STOPPED):
                return
            await self._run(tenant)

    async def _run(self, tenant: str) -> None:
        async def bound(method: str, params: dict[str, Any]) -> Any:
            return await self._send(method, params, tenant)

        self._states[tenant] = seed_transition(
            SeedState.NOT_ATTEMPTED, SeedEvent.FIRST_GATE_READ
        )
        event = SeedEvent.ALL_HANDLED
        try:
            await self._meet_stored_state(bound, tenant)
            await self._store(bound, tenant, SeedState.SEEDING)
            result = await seed_default_rules(bound, tenant, self._operations)
            if not result["seeded"]:
                event = SeedEvent.READ_FAILED
        except Exception:
            logger.exception("approval rule seed stopped for tenant %s", tenant)
            event = SeedEvent.READ_FAILED
        final = seed_transition(SeedState.SEEDING, event)
        self._states[tenant] = final
        try:
            await self._store(bound, tenant, final)
        except Exception:
            logger.exception("the seed state of tenant %s was not stored", tenant)

    async def _meet_stored_state(self, send: Send, tenant: str) -> None:
        """Apply ``process_restart`` to the state a previous run left on the seed node."""
        held = await _read_nodes(send, [seed_node_id(tenant)])
        node = held.get(seed_node_id(tenant))
        if not node or node.get("tenant") != tenant:
            return
        stored = SeedState(node["seed_state"])
        if stored is SeedState.SEEDING:
            # The process that wrote Seeding died before it finished: that is a stop.
            stored = seed_transition(stored, SeedEvent.READ_FAILED)
        seed_transition(stored, SeedEvent.PROCESS_RESTART)

    async def _store(self, send: Send, tenant: str, state: SeedState) -> None:
        node = {
            "type": "ApprovalRuleSeed",
            "node_type": "ApprovalRuleSeed",
            "tenant": tenant,
            "seed_state": state.value,
        }
        await send(
            "AddNode",
            {"node_id": seed_node_id(tenant), "properties_msgpack": _pack(node)},
        )


def tenant_seeder(
    send: Callable[[str, dict[str, Any], str], Awaitable[Any]],
    operations: Iterable[Any],
) -> TenantSeeder:
    """The seeder of every tenant of this process (R992.2)."""
    return TenantSeeder(send, operations)
