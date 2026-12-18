"""The default-rule seed is one machine per tenant (ARBORA-OPS-R992.2)."""

from __future__ import annotations

import itertools
from typing import Any

import pytest

from arbora.api.invoke.approval_rules import (
    SEED_EDGES,
    SeedEvent,
    SeedState,
    TenantSeedTransitionIllegal,
    TenantSeeder,
    seed_node_id,
    seed_transition,
)
from arbora.api.invoke.gate_class import STRICT_DEFAULT, engine_gate_reader, resolve_gate
from arbora.api.ops.registry_factory import get_registry
from tests.api.test_single_person_approvals import Graph, _run

pytestmark = pytest.mark.spec("ARBORA-OPS-R992.2")

S, V = SeedState, SeedEvent


@pytest.mark.parametrize(
    ("state", "event", "target"),
    [pytest.param(s, e, t, id=f"{s}-{e}-{t}") for (s, e), t in SEED_EDGES.items()],
)
def test_legal_edge(state: SeedState, event: SeedEvent, target: SeedState) -> None:
    assert seed_transition(state, event) is target
    assert len(SEED_EDGES) == 5


def test_every_illegal_pair_is_refused() -> None:
    illegal = [p for p in itertools.product(S, V) if p not in SEED_EDGES]
    assert len(illegal) == 11
    for state, event in illegal:
        with pytest.raises(TenantSeedTransitionIllegal) as refused:
            seed_transition(state, event)
        assert refused.value.code == "TENANT_SEED_TRANSITION_ILLEGAL"
        assert refused.value.machine == "tenant_seed"
        assert (refused.value.from_state, refused.value.event) == (state, event)


def _seeder(graphs: dict[str, Graph]) -> tuple[TenantSeeder, Any]:
    async def send(method: str, params: dict[str, Any], tenant: str) -> Any:
        return await graphs.setdefault(tenant, Graph()).send(method, params)

    return TenantSeeder(send, list(get_registry())), send


def test_the_state_is_stored_on_the_tenant_seed_node_and_survives_a_restart() -> None:
    graphs: dict[str, Graph] = {}
    seeder, send = _seeder(graphs)
    assert seeder.state("t1") is S.NOT_ATTEMPTED
    _run(seeder("t1"))
    assert seeder.state("t1") is S.SEEDED
    assert graphs["t1"].nodes[seed_node_id("t1")]["seed_state"] == "Seeded"
    count = len(graphs["t1"].nodes)
    # The next start meets the stored state with process_restart and handles nothing marked.
    restarted = TenantSeeder(send, list(get_registry()))
    _run(restarted("t1"))
    assert restarted.state("t1") is S.SEEDED and len(graphs["t1"].nodes) == count


def test_a_failed_read_stops_the_seed_and_the_strict_default_applies(
    caplog: pytest.LogCaptureFixture,
) -> None:
    graphs: dict[str, Graph] = {}

    async def send(method: str, params: dict[str, Any], tenant: str) -> Any:
        if method == "GetNodePropertiesBatch":
            raise OSError("the engine did not answer")
        return await graphs.setdefault(tenant, Graph()).send(method, params)

    seeder = TenantSeeder(send, list(get_registry()))
    read = engine_gate_reader(send, seeder)
    for _ in range(2):
        assert _run(resolve_gate(read, "deploy.manifest.apply", "t1")) == STRICT_DEFAULT
    assert seeder.state("t1") is S.STOPPED
    assert graphs["t1"].nodes[seed_node_id("t1")]["seed_state"] == "Stopped"
    assert [r for r in caplog.records if r.levelname == "ERROR"]


def test_two_tenants_never_share_a_marker_or_a_rule() -> None:
    graph = Graph()

    async def send(method: str, params: dict[str, Any], tenant: str) -> Any:
        return await graph.send(method, params)

    seeder = TenantSeeder(send, list(get_registry()))
    _run(seeder("t1"))
    before = {k: dict(v) for k, v in graph.nodes.items()}
    _run(seeder("t2"))
    after = {k: v for k, v in graph.nodes.items() if k not in before}
    assert after and all(node["tenant"] == "t2" for node in after.values())
    assert all(":t2" not in key or key in after for key in graph.nodes)
    # Seeding t2 changed nothing of t1.
    assert all(graph.nodes[key] == value for key, value in before.items())
