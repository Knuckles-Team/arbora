"""An approval rule is one stored state with three events (ARBORA-OPS-R992)."""

from __future__ import annotations

import itertools
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.api.invoke.approval_rules import (
    RULE_EDGES,
    ApprovalRuleTransitionIllegal,
    RuleEvent,
    RuleState,
    default_rules,
    rule_node_id,
    seed_default_rules,
    transition,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import approval_rule_admin as admin
from arbora.api.ops.registry_factory import get_registry
from tests.api._lane_double import EngineDouble, context
from tests.api.test_single_person_approvals import Graph

pytestmark = pytest.mark.spec("ARBORA-OPS-R992")

R, E = RuleState, RuleEvent
KIND = "restart.service"
SET = {
    "action_kind": KIND,
    "required_role": "ops",
    "quorum": 1,
    "gate_class": "production_qa",
    "expiry_ms": 3_600_000,
}


@pytest.mark.parametrize(
    ("state", "event", "target"),
    [pytest.param(s, e, t, id=f"{s}-{e}-{t}") for (s, e), t in RULE_EDGES.items()],
)
def test_legal_edge(state: RuleState, event: RuleEvent, target: RuleState) -> None:
    assert transition(state, event) is target
    assert len(RULE_EDGES) == 8


def test_every_illegal_pair_is_refused() -> None:
    illegal = [p for p in itertools.product(R, E) if p not in RULE_EDGES]
    assert len(illegal) == 4
    # The seed is refused in every state but Unseeded; a stripped rule cannot be removed.
    assert {(s, e) for s, e in illegal} == {
        (R.SEEDED_DEFAULT, E.SEED),
        (R.OPERATOR_RULE, E.SEED),
        (R.STRIPPED, E.SEED),
        (R.STRIPPED, E.REMOVE),
    }
    for state, event in illegal:
        with pytest.raises(ApprovalRuleTransitionIllegal) as refused:
            transition(state, event)
        assert refused.value.code == "APPROVAL_RULE_TRANSITION_ILLEGAL"
        assert refused.value.machine == "approval_rule"
        assert (refused.value.from_state, refused.value.event) == (state, event)


class _Runtime:
    def __init__(self, client: EngineDouble) -> None:
        self.client = client

    def as_service(self, tenant: str, *, required_scopes: frozenset[str]) -> Any:
        import contextlib

        @contextlib.asynccontextmanager
        async def door() -> Any:
            yield self.client

        return door()


def _admin(
    monkeypatch: pytest.MonkeyPatch, graph: Graph, roles: tuple[str, ...]
) -> Any:
    """An operator context over one in-memory graph, written only by the process client."""
    nodes = graph.nodes

    def create(p: dict[str, Any]) -> bool:
        if p["node_id"] in nodes:
            return False
        nodes[p["node_id"]] = msgpack.unpackb(p["properties_msgpack"], raw=False)
        return True

    def cas(p: dict[str, Any]) -> bool:
        node = nodes[p["node_id"]]
        want = msgpack.unpackb(p["conditions_msgpack"], raw=False)
        if any(node.get(k) != v for k, v in want.items()):
            return False
        node.update(msgpack.unpackb(p["updates_msgpack"], raw=False))
        return True

    caller_client = EngineDouble(
        GetNodePropertiesBatch=lambda p: [[i, nodes.get(i)] for i in p["node_ids"]]
    )
    process = EngineDouble(CreateNodeIfAbsent=create, CompareAndSetNodeFields=cas)
    ctx = context(caller_client, monkeypatch, tenant="t1")
    ctx.caller = SimpleNamespace(
        tenant="t1", principal="human:ann", roles=roles, engine_claims={}
    )
    ctx.service_identity = False
    ctx.operation_services = SimpleNamespace(runtime=_Runtime(process))
    return ctx


async def _code(coro: Any) -> str:
    with pytest.raises(OperationRefused) as refused:
        await coro
    return refused.value.code


@pytest.mark.asyncio
async def test_the_rule_walks_its_states_and_stores_each(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = Graph()
    ctx = _admin(monkeypatch, graph, ("operator",))
    node = rule_node_id("t1", KIND)
    await admin.handle_rule_set(ctx, SET, None)  # type: ignore[arg-type]
    assert graph.nodes[node]["rule_state"] == "OperatorRule"
    await admin.handle_rule_set(ctx, {**SET, "quorum": 2}, None)  # type: ignore[arg-type]
    assert graph.nodes[node]["approvalQuorum"] == 2
    await admin.handle_rule_remove(ctx, {"action_kind": KIND}, None)  # type: ignore[arg-type]
    assert graph.nodes[node]["rule_state"] == "Stripped"
    assert graph.nodes[node]["approvalActionKind"] == ""
    # Removing a stripped rule has no edge: refused, and the stored state is unchanged.
    removal = admin.handle_rule_remove(ctx, {"action_kind": KIND}, None)  # type: ignore[arg-type]
    assert await _code(removal) == "APPROVAL_RULE_TRANSITION_ILLEGAL"
    assert graph.nodes[node]["rule_state"] == "Stripped"
    await admin.handle_rule_set(ctx, SET, None)  # type: ignore[arg-type]
    assert graph.nodes[node]["rule_state"] == "OperatorRule"


@pytest.mark.asyncio
async def test_a_removed_rule_is_never_reseeded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = Graph()
    operations = list(get_registry())
    first = await seed_default_rules(graph.send, "t1", operations)
    assert first["written"] > 0
    kind = default_rules("t1", operations)[0][1]["approvalActionKind"]
    ctx = _admin(monkeypatch, graph, ("operator",))
    assert graph.nodes[rule_node_id("t1", kind)]["rule_state"] == "SeededDefault"
    await admin.handle_rule_remove(ctx, {"action_kind": kind}, None)  # type: ignore[arg-type]
    again = await seed_default_rules(graph.send, "t1", operations)
    assert again["written"] == 0
    assert graph.nodes[rule_node_id("t1", kind)]["rule_state"] == "Stripped"
    assert graph.resolve(kind) == {"gate": "unresolved"}


@pytest.mark.asyncio
async def test_a_non_operator_cannot_set_or_remove(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = Graph()
    ctx = _admin(monkeypatch, graph, ("ops",))
    assert await _code(admin.handle_rule_set(ctx, SET, None)) == "POLICY_DENIED"  # type: ignore[arg-type]
    removal = admin.handle_rule_remove(ctx, {"action_kind": KIND}, None)  # type: ignore[arg-type]
    assert await _code(removal) == "POLICY_DENIED"
    assert graph.nodes == {}


@pytest.mark.asyncio
async def test_one_of_two_concurrent_writers_wins(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = Graph()
    ctx = _admin(monkeypatch, graph, ("operator",))
    await admin.handle_rule_set(ctx, SET, None)  # type: ignore[arg-type]
    node = graph.nodes[rule_node_id("t1", KIND)]
    # A writer that read OperatorRule finds the stored state moved before its write.
    node["rule_state"] = "Stripped"
    held = dict(node, rule_state="OperatorRule")
    stale = admin._store_rule(ctx, rule_node_id("t1", KIND), held, R.OPERATOR_RULE, {"x": 1})
    assert await _code(stale) == "REVISION_CONFLICT"


@pytest.mark.asyncio
async def test_a_rule_node_without_a_stored_state_is_refused_not_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph = Graph()
    node = rule_node_id("t1", KIND)
    graph.nodes[node] = {
        "type": "ApprovalRule",
        "tenant": "t1",
        "approvalActionKind": KIND,
        "approvalRequiredRole": "ops",
    }
    ctx = _admin(monkeypatch, graph, ("operator",))
    refusal = admin.handle_rule_set(ctx, SET, None)  # type: ignore[arg-type]
    assert await _code(refusal) == "APPROVAL_RULE_STATE_INVALID"
    assert "rule_state" not in graph.nodes[node]
    # The seed stops on it, loudly, and writes nothing over it.
    operations = list(get_registry())
    seeded_id, seeded = default_rules("t1", operations)[0]
    graph.nodes[seeded_id] = {k: v for k, v in seeded.items() if k != "rule_state"}
    stopped = await seed_default_rules(graph.send, "t1", operations)
    assert stopped["seeded"] is False and stopped["retry"] is True
    assert "rule_state" not in graph.nodes[seeded_id]
