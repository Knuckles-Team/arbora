"""The seed of a tenant's default approval rules: one machine, one try at a time."""

from __future__ import annotations

import asyncio
import itertools
import threading
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.action_class import shown_class
from arbora.api.invoke.approval_seeding import (
    INITIAL,
    SEED_EDGES,
    TERMINALS,
    SeedEvent,
    SeedState,
    SeedTransitionRefused,
    TenantSeeds,
    transition,
)
from arbora.api.invoke.gate_class import (
    STRICT_DEFAULT,
    GateUnreadable,
    current_gate,
    engine_gate_reader,
    resolve_gate,
)
from arbora.api.ops.approval_rule_admin import gate_subject
from arbora.api.ops.registry_factory import get_registry
from arbora.mcp_server.approval_seed import approval_seed_probe
from arbora.mcp_server.process_send import require_own
from arbora.observability.runtime_health import approval_seed_state, failing_checks
from tests.api.test_single_person_approvals import Graph

S, E = SeedState, SeedEvent
OPERATIONS = list(get_registry())
GATED = "deploy.manifest.apply"


def _asked(method: str, params: dict[str, Any]) -> str:
    """``seed`` when the seed asks for its markers, and not a reader for one rule."""
    seeds = "approval-rule-seeded" in str(params.get("node_ids"))
    return "seed" if seeds and method == "GetNodePropertiesBatch" else method


class Engine:
    """The graphs of several tenants; ``hold`` keeps the seed waiting, ``fault`` stops it."""

    def __init__(self) -> None:
        self.graphs: dict[str, Graph] = {}
        self.hold = threading.Event()
        self.hold.set()
        self.fault: Exception | None = None
        self.asked: list[tuple[str, str]] = []

    async def send(self, method: str, params: dict[str, Any], tenant: str) -> Any:
        require_own(method, params)
        asked = _asked(method, params)
        self.asked.append((tenant, asked))
        if asked == "seed":
            while not self.hold.is_set():
                await asyncio.sleep(0.005)
            if self.fault is not None:
                raise self.fault
        return await self.graphs.setdefault(tenant, Graph()).send(method, params)

    def seeds_of(self, tenant: str) -> int:
        return self.asked.count((tenant, "seed"))


def _reach(state: SeedState) -> list[SeedEvent]:
    return {
        S.NOT_ATTEMPTED: [],
        S.SEEDING: [E.BEGIN],
        S.SEEDED: [E.BEGIN, E.ALL_HANDLED],
        S.STOPPED: [E.BEGIN, E.STOP],
    }[state]


@pytest.mark.spec("ARBORA-OPS-R992.2")
@pytest.mark.parametrize(("state", "event"), itertools.product(S, E))
def test_each_pair_moves_as_the_table_says_or_is_refused(
    state: SeedState, event: SeedEvent
) -> None:
    current = INITIAL
    for step in _reach(state):
        current = transition(current, step)
    assert current is state
    if (state, event) in SEED_EDGES:
        assert transition(state, event) is SEED_EDGES[state, event]
        assert state not in TERMINALS
        return
    with pytest.raises(SeedTransitionRefused, match="SEED_TRANSITION_ILLEGAL") as no:
        transition(state, event)
    assert (no.value.from_state, no.value.event) == (state, event)


@pytest.mark.spec("ARBORA-HOST-R051.3")
def test_a_reader_waits_for_a_seed_that_runs_on_another_loop() -> None:
    engine = Engine()
    engine.hold.clear()
    seeds = TenantSeeds(engine.send, OPERATIONS)
    start = threading.Thread(target=lambda: asyncio.run(seeds.ensure("t1")))
    start.start()
    while seeds.state("t1") is not S.SEEDING:
        time.sleep(0.001)

    async def read() -> Any:
        reading = asyncio.create_task(
            current_gate(engine_gate_reader(engine.send, seeds.ensure), GATED, "t1")
        )
        await asyncio.sleep(0.05)
        assert not reading.done()
        assert ("t1", "ApprovalGateResolve") not in engine.asked
        engine.hold.set()
        return await reading

    gate = asyncio.run(read())
    start.join()
    assert (gate.source, gate.approver_roles) == ("engine", ("operator",))
    assert engine.seeds_of("t1") == 1


@pytest.mark.spec("ARBORA-HOST-R051.3")
def test_the_wait_ends_and_a_rule_that_is_not_there_makes_nothing_free() -> None:
    engine = Engine()
    engine.hold.clear()
    seeds = TenantSeeds(engine.send, OPERATIONS, wait_s=0.05)
    read = engine_gate_reader(engine.send, seeds.ensure)

    async def ask() -> None:
        began = time.monotonic()
        results = await asyncio.gather(
            *(current_gate(read, GATED, "t1") for _ in range(3)), return_exceptions=True
        )
        assert time.monotonic() - began < 5
        assert all(isinstance(result, GateUnreadable) for result in results)
        # The plan may be issued, under the strict default that no confirmation passes.
        assert await resolve_gate(read, GATED, "t1") == STRICT_DEFAULT

    asyncio.run(ask())
    assert seeds.state("t1") is S.STOPPED
    assert engine.seeds_of("t1") == 1


@pytest.mark.spec("ARBORA-HOST-R051.3")
def test_after_a_seed_that_failed_a_rule_of_the_engine_still_counts() -> None:
    engine = Engine()
    engine.fault = OSError("the engine did not answer")
    seeds = TenantSeeds(engine.send, OPERATIONS)
    engine.graphs["t1"] = Graph()
    engine.graphs["t1"].nodes["rule:mine"] = {
        "type": "ApprovalRule",
        "approvalActionKind": GATED,
        "approvalQuorum": 1,
        "approvalRequiredRole": "operator",
        "approvalGateClass": "production_qa",
        "approvalExpiryMs": 60_000,
    }
    read = engine_gate_reader(engine.send, seeds.ensure)
    assert asyncio.run(current_gate(read, GATED, "t1")).source == "engine"
    with pytest.raises(GateUnreadable):
        asyncio.run(current_gate(read, "deploy.ontology.import", "t1"))


@pytest.mark.spec("ARBORA-HOST-R051.3")
def test_a_rule_change_waits_for_the_rule_it_replaces() -> None:
    """Without the seeded rule a weaker one would pass as a first choice."""
    engine = Engine()
    engine.fault = OSError("the engine did not answer")
    now = [0.0]
    seeds = TenantSeeds(engine.send, OPERATIONS, clock=lambda: now[0])
    read = engine_gate_reader(engine.send, seeds.ensure)
    change = {
        "action_kind": GATED,
        "required_role": "viewer",
        "quorum": 1,
        "gate_class": "production_qa",
        "expiry_ms": 60_000,
    }

    def subject(op: str) -> str:
        return asyncio.run(gate_subject(op, change, read, "t1", OPERATIONS))

    for op in ("approvals.rules.set", "approvals.rules.remove"):
        with pytest.raises(GateUnreadable):
            subject(op)
    engine.fault, now[0] = None, 61.0
    assert shown_class(subject("approvals.rules.set")) == GATED


@pytest.mark.spec("ARBORA-OPS-R992.2")
def test_two_tenants_are_seeded_apart() -> None:
    engine = Engine()
    seeds = TenantSeeds(engine.send, OPERATIONS)
    assert asyncio.run(seeds.ensure("t1"))
    assert seeds.state("t2") is S.NOT_ATTEMPTED
    engine.fault = OSError("the engine did not answer")
    assert not asyncio.run(seeds.ensure("t2"))
    assert (seeds.state("t1"), seeds.stopped()) == (S.SEEDED, 1)
    assert "t1" in "".join(engine.graphs["t1"].nodes)
    assert not engine.graphs["t2"].nodes if "t2" in engine.graphs else True


@pytest.mark.spec("ARBORA-OPS-R992.2")
def test_a_caller_that_goes_away_leaves_the_seed_to_the_next() -> None:
    engine = Engine()
    engine.hold.clear()
    seeds = TenantSeeds(engine.send, OPERATIONS)

    async def leave() -> None:
        going = asyncio.create_task(seeds.ensure("t1"))
        await asyncio.sleep(0.02)
        going.cancel()
        await asyncio.gather(going, return_exceptions=True)

    asyncio.run(leave())
    assert seeds.state("t1") is S.STOPPED
    engine.hold.set()
    assert not asyncio.run(seeds.ensure("t1"))  # a reader keeps the pause
    assert asyncio.run(seeds.ensure("t1", at_once=True))


def _report(change: Callable[[TenantSeeds, Engine], None]) -> dict[str, Any]:
    engine = Engine()
    seeds = TenantSeeds(engine.send, OPERATIONS)
    change(seeds, engine)
    check = approval_seed_probe(seeds, lambda: "t1", SimpleNamespace())
    return {"checks": [check]}


def _stop(tenant: str) -> Callable[[TenantSeeds, Engine], None]:
    def change(seeds: TenantSeeds, engine: Engine) -> None:
        engine.fault = OSError("the engine did not answer")
        asyncio.run(seeds.ensure(tenant))
        engine.fault = None
        if tenant != "t1":
            asyncio.run(seeds.ensure("t1"))

    return change


@pytest.mark.spec("ARBORA-OPS-R918.8.2")
@pytest.mark.parametrize(
    ("change", "state", "status", "failing"),
    [
        (lambda *_: None, "not_attempted", "degraded", []),
        (lambda seeds, _: seeds._begins("t1", False), "seeding", "degraded", []),
        (lambda seeds, _: asyncio.run(seeds.ensure("t1")), "seeded", "ok", []),
        (_stop("t1"), "retry", "unhealthy", ["approval_seed"]),
        (_stop("t2"), "seeded", "degraded", []),
    ],
    ids=["before", "running", "done", "refused", "another-tenant"],
)
def test_readiness_names_where_the_seed_is(
    change: Any, state: str, status: str, failing: list[str]
) -> None:
    """Only a refused seed of the host's own tenant holds the host not ready."""
    report = _report(change)
    assert approval_seed_state(report) == state
    assert report["checks"][0]["status"] == status
    assert ("reason" in report["checks"][0]) is (status != "ok")
    assert failing_checks(report) == failing


@pytest.mark.spec("ARBORA-OPS-R918.8.2")
def test_a_name_outside_the_closed_set_stays_inside() -> None:
    check = {"name": "approval_seed", "detail": {"approval_seed": "/secret/path"}}
    assert approval_seed_state({"checks": [check]}) is None
    assert approval_seed_state({"checks": []}) is None
