"""DCA plans: one proposal per occurrence, engine sizing, missed reported (ARBORA-DATA-MARKET-R006)."""

from __future__ import annotations

import copy
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.api.domain.finance.dca import (
    DCAEvaluationError,
    DCAHost,
    DCAPlan,
    evaluate_dca,
    minor_units,
    quantity_for_notional,
    run_dca_due,
)
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import dca as ops
from arbora.api.ops.registry_factory import get_registry
from arbora.run_origin import agent_run
from tests.api._served_support import person
from tests.finance._receipt_engine import ReceiptMachine
from tests.mcp_server._read_port_double import FakeReadPort

NO_OP: Any = None


def plan(**over: Any) -> DCAPlan:
    base: dict[str, Any] = {
        "plan_id": "p1",
        "revision": 3,
        "owner": "o1",
        "tenant_id": "t1",
        "symbol": "VTI",
        "account_id": "acct-1",
        "amount": Decimal("25.50"),
        "currency": "USD",
        "timezone": "America/Chicago",
        "recurrence_rule": "weekly:mon@09:00",
        "mode": "paper",
    }
    return DCAPlan.model_validate({**base, **over})


class Host(DCAHost):
    def __init__(self) -> None:
        self.paper: list[Any] = []
        self.missed_events: list[tuple[str, str]] = []
        self.fail_paper = False

    async def submit_paper(self, plan: DCAPlan, proposal: Any) -> None:
        if self.fail_paper:
            raise ConnectionError("paper door down")
        self.paper.append(proposal)

    async def missed(self, plan: DCAPlan, occurrence: str, reason: str) -> None:
        self.missed_events.append((occurrence, reason))


class Evaluator:
    def __init__(self) -> None:
        self.sent: list[dict[str, Any]] = []

    async def send(self, method: str, params: dict[str, Any]) -> Any:
        assert method == "FinanceMarket"
        self.sent.append(params)
        spec = params["op"]["spec"]["kind"]["DollarCostAverageFixedAmount"]
        return {
            "strategy_version": 1,
            "side": "Buy",
            "amount_minor_units": spec["amount_minor_units"],
        }


def test_minor_units_convert_by_currency_and_refuse_fractions() -> None:
    assert minor_units(Decimal("25.50"), "USD") == 2550
    assert minor_units(Decimal("500"), "JPY") == 500
    assert minor_units(Decimal("1.234"), "KWD") == 1234
    with pytest.raises(DCAEvaluationError):
        minor_units(Decimal("1.005"), "USD")


def test_quantity_is_exact_decimal_rounded_down_and_never_the_notional() -> None:
    assert quantity_for_notional(Decimal("100"), Decimal("3")) == Decimal("33.33333333")
    assert quantity_for_notional(Decimal("25.50"), Decimal("250")) == Decimal("0.102")
    for notional, price in (
        (Decimal("1"), Decimal("0")),
        (Decimal("1E-9"), Decimal("1")),
    ):
        with pytest.raises(DCAEvaluationError):
            quantity_for_notional(notional, price)


@pytest.mark.asyncio
async def test_the_evaluator_is_the_engines() -> None:
    evaluator = Evaluator()
    answer = await evaluate_dca(evaluator.send, plan())
    assert answer["amount_minor_units"] == 2550
    assert evaluator.sent == [
        {
            "op": {
                "op": "strategy_evaluate",
                "spec": {
                    "version": 1,
                    "kind": {
                        "DollarCostAverageFixedAmount": {"amount_minor_units": 2550}
                    },
                },
            }
        }
    ]


@pytest.mark.asyncio
async def test_replay_and_clock_drift_yield_one_proposal_and_missed_is_reported() -> (
    None
):
    machine = ReceiptMachine()
    evaluator = Evaluator()
    host = Host()
    engine = machine.engine()
    occurrence = "p1:2026-03-09T09:00[America/Chicago]"
    outcomes = [
        await run_dca_due(engine, evaluator.send, host, plan(), occurrence)
        for _ in range(3)
    ]
    assert outcomes == ["proposed", "duplicate", "duplicate"]
    assert len(host.paper) == 1 and len(evaluator.sent) == 1
    # A paper door failure is a missed occurrence, reported once and never retried blind.
    host.fail_paper = True
    later = "p1:2026-03-16T09:00[America/Chicago]"
    assert await run_dca_due(engine, evaluator.send, host, plan(), later) == "missed"
    assert await run_dca_due(engine, evaluator.send, host, plan(), later) == "duplicate"
    assert host.missed_events == [(later, "ConnectionError")]
    # A live plan stays a proposal: no paper submission.
    host.fail_paper = False
    live = plan(mode="live", plan_id="p2")
    await run_dca_due(engine, evaluator.send, host, live, occurrence)
    assert len(host.paper) == 1
    # A paused plan does nothing.
    assert (
        await run_dca_due(engine, evaluator.send, host, plan(paused=True), "x")
        == "paused"
    )


@pytest.mark.asyncio
async def test_a_revised_plan_never_collides_with_earlier_proposals() -> None:
    machine = ReceiptMachine()
    evaluator, host = Evaluator(), Host()
    occurrence = "p1:2026-03-09T09:00[America/Chicago]"
    one = await run_dca_due(
        machine.engine(), evaluator.send, host, plan(revision=3), occurrence
    )
    two = await run_dca_due(
        machine.engine(), evaluator.send, host, plan(revision=4), occurrence
    )
    assert (one, two) == ("proposed", "proposed")


class PlanEngine:
    """Plan nodes with a compare-and-set, as the engine holds them."""

    def __init__(self) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}

    async def send(
        self, _c: Any, method: str, params: dict[str, Any], **_k: Any
    ) -> Any:
        if method == "GetNodePropertiesBatch":
            return [[n, self.nodes.get(n)] for n in params["node_ids"]]
        if method == "CreateNodeIfAbsent":
            self.nodes.setdefault(
                params["node_id"], msgpack.unpackb(params["properties_msgpack"])
            )
            return True
        assert method == "CompareAndSetNodeFields"
        node = self.nodes[params["node_id"]]
        for key, value in msgpack.unpackb(params["conditions_msgpack"]).items():
            if node.get(key) != value:
                return False
        node.update(msgpack.unpackb(params["updates_msgpack"]))
        return True


def ctx(name: str = "ann", tenant: str = "t1", *more: str) -> Any:
    """A signed-in person's own request."""
    actor = person(name, tenant, more)
    session = SimpleNamespace(actor=actor, scopes=frozenset(more))
    caller = SimpleNamespace(tenant=tenant, principal=actor.actor_id, session=session)
    port = FakeReadPort({tenant: "acct-1"})
    return SimpleNamespace(
        caller=caller, services={"finance_read_port": port}, idempotency_key="k"
    )


SET: dict[str, Any] = {
    "plan_id": "p1",
    "symbol": "VTI",
    "account": "acct-1",
    "amount": "25.50",
    "currency": "USD",
    "timezone": "America/Chicago",
    "recurrence": "weekly:mon@09:00",
    "bounds": {},
    "mode": "paper",
    "expected_revision": 0,
}
STOP: dict[str, Any] = {"plan_id": "p1", "paused": True, "expected_revision": 3}


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> PlanEngine:
    """The engine with a plan of ann, from before plans were closed."""
    fake = PlanEngine()
    fake.nodes[ops.plan_node_id("t1", "p1")] = plan(owner="person:ann").model_dump(
        mode="json"
    )
    monkeypatch.setattr(ops, "engine_send", fake.send)
    return fake


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-DATA-MARKET-R006.1")
@pytest.mark.parametrize(
    ("handler", "params"),
    [
        ("set", SET),
        ("set", {**SET, "plan_id": "p2"}),
        ("set", {**SET, "expected_revision": 3}),
        ("pause", {**STOP, "paused": False}),
    ],
)
async def test_no_plan_is_started_replaced_or_resumed(
    engine: PlanEngine, handler: str, params: dict[str, Any]
) -> None:
    """Nobody waits for an order that never comes."""
    before = copy.deepcopy(engine.nodes)
    act = getattr(ops, f"handle_dca_plans_{handler}")
    with pytest.raises(OperationRefused) as closed:
        await act(ctx("ann", "t1", "ops:admin"), params, NO_OP)
    assert closed.value.code == "UNAVAILABLE"
    assert "do not run in this release" in closed.value.details["reason"]
    assert engine.nodes == before


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-DATA-MARKET-R006.1")
async def test_the_owner_pauses_a_plan_by_its_revision(engine: PlanEngine) -> None:
    paused = await ops.handle_dca_plans_pause(ctx(), STOP, NO_OP)
    assert paused["value"] == {"plan_id": "p1", "revision": 4, "paused": True}
    stored = engine.nodes[ops.plan_node_id("t1", "p1")]
    assert stored["paused"] is True and stored["revision"] == 4
    with pytest.raises(OperationRefused) as stale:
        await ops.handle_dca_plans_pause(ctx(), STOP, NO_OP)
    assert stale.value.code == "CONFLICT"


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-DATA-MARKET-R006.1")
async def test_only_its_owner_or_an_administrator_pauses_a_plan(
    engine: PlanEngine,
) -> None:
    before = copy.deepcopy(engine.nodes)
    for stranger in (ctx("bob"), ctx("ann", "t2", "ops:admin")):
        with pytest.raises(OperationRefused) as absent:
            await ops.handle_dca_plans_pause(stranger, STOP, NO_OP)
        # A plan of somebody else answers like one that is not there.
        assert absent.value.code == "NOT_FOUND"
    assert engine.nodes == before
    root = ctx("root", "t1", "ops:admin")
    # An agent of an administrator is no administrator.
    with agent_run(), pytest.raises(OperationRefused):
        await ops.handle_dca_plans_pause(root, STOP, NO_OP)
    done = await ops.handle_dca_plans_pause(root, STOP, NO_OP)
    assert done["value"]["paused"] is True


@pytest.mark.spec("ARBORA-DATA-MARKET-R006.1")
def test_only_the_pause_of_a_plan_is_offered() -> None:
    spec = get_registry().get("dca.plans.pause")
    assert spec is not None and spec.scopes == frozenset({"finance:track"})
    assert get_registry().get("dca.plans.set") is None
    declared = {op.id for op in ops.operations()}
    assert declared == set(ops.NATIVE_IDEMPOTENCY)
