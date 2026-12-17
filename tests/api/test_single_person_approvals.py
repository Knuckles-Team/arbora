"""A fresh store is usable, and a deployment of one person works (ARBORA-OPS-R918.8, R918.9).

The first start seeds default approval rules once. One person approves an agent's
proposal, confirms their own destructive plan on the console, and re-authenticates to
approve their own money proposal only while they are the tenant's one human. An agent, a
service identity, a delegated token and a forged claim never count as that person.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.api.invoke.approval_rules import default_rules, seed_default_rules
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.pipeline_authority import _console_ready
from arbora.api.invoke.plan import EgPlanStore, PlanBinding
from arbora.api.ops import approvals
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import PrincipalRule, Surface

NOW = 1_000_000
ROLE = "operator"


# ------------------------------------------------------------------ the seed


class Graph:
    """The engine node methods the seed uses, over one dict."""

    def __init__(self) -> None:
        self.nodes: dict[str, dict[str, Any]] = {}

    async def send(self, method: str, params: dict[str, Any]) -> Any:
        if method == "CreateNodeIfAbsent":
            if params["node_id"] in self.nodes:
                return False
            self.nodes[params["node_id"]] = msgpack.unpackb(
                params["properties_msgpack"], raw=False
            )
            return True
        if method == "GetNodePropertiesBatch":
            return [[i, self.nodes.get(i)] for i in params["node_ids"]]
        if method == "ApprovalGateResolve":
            return self.resolve(params["request"]["operation"])
        raise AssertionError(method)

    def resolve(self, op_id: str) -> dict[str, Any]:
        rules = [
            r
            for r in self.nodes.values()
            if r.get("type") == "ApprovalRule" and r["approvalActionKind"] == op_id
        ]
        return {"gate": "single" if rules else "unresolved"}


def _run(coro: Any) -> Any:
    return asyncio.run(coro)


def _rules(graph: Graph) -> dict[str, dict[str, Any]]:
    return {
        n["approvalActionKind"]: n
        for n in graph.nodes.values()
        if n.get("type") == "ApprovalRule"
    }


@pytest.mark.spec("ARBORA-OPS-R918.8")
def test_the_first_start_seeds_the_gated_operations() -> None:
    operations = list(get_registry())
    graph = Graph()
    first = _run(seed_default_rules(graph.send, "t1", operations))
    rules = _rules(graph)
    assert first["seeded"] and first["written"] == len(rules) > 0
    destructive = {
        o.id for o in operations if o.effect.value in {"destructive", "admin"}
    }
    assert destructive <= set(rules)
    assert {"orders.change", "wallet.operate"} <= set(rules)
    assert rules["orders.change"]["approvalGateClass"] == "money_movement"
    assert {r["approvalRequiredRole"] for r in rules.values()} == {ROLE}
    assert {r["approvalQuorum"] for r in rules.values()} == {1}


@pytest.mark.spec("ARBORA-OPS-R918.8")
def test_a_second_start_writes_nothing_and_an_operators_edit_stays() -> None:
    operations = list(get_registry())
    graph = Graph()
    _run(seed_default_rules(graph.send, "t1", operations))
    some = next(i for i, n in graph.nodes.items() if n.get("type") == "ApprovalRule")
    graph.nodes[some]["approvalQuorum"] = 2
    gone = next(
        i for i in graph.nodes if i.startswith("approval-rule:default:") and i != some
    )
    del graph.nodes[gone]
    again = _run(seed_default_rules(graph.send, "t1", operations))
    assert again == {"seeded": False, "written": 0, "kept": 0}
    assert graph.nodes[some]["approvalQuorum"] == 2
    assert gone not in graph.nodes


@pytest.mark.spec("ARBORA-OPS-R918.8")
def test_an_operators_own_rule_is_kept_on_the_first_start() -> None:
    operations = list(get_registry())
    graph = Graph()
    target = default_rules("t1", operations)[0][1]["approvalActionKind"]
    graph.nodes["rule:mine"] = {
        "type": "ApprovalRule",
        "approvalActionKind": target,
        "approvalQuorum": 2,
    }
    done = _run(seed_default_rules(graph.send, "t1", operations))
    assert done["kept"] == 1
    mine = [n for n in graph.nodes.values() if n.get("approvalActionKind") == target]
    assert mine == [graph.nodes["rule:mine"]]


# ------------------------------------------------------------- the plan door


class Leases:
    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}

    async def issue(self, **fields: Any) -> dict[str, Any]:
        self.rows[fields["lease_id"]] = {**fields, "status": "active", "revision": 1}
        return {"outcome": "issued"}

    async def get(self, *, tenant: str, lease_id: str) -> Any:
        return self.rows.get(lease_id)

    async def transition(self, **r: Any) -> dict[str, Any]:
        row = self.rows[r["lease_id"]]
        row.update(status=r["to"], revision=row["revision"] + 1)
        return {"outcome": "applied"}


def _gate(**changes: Any) -> Any:
    from arbora.api.invoke.gate_class import GateResolution

    base: dict[str, Any] = {
        "gate_class": "production_qa",
        "approver_roles": (ROLE,),
        "expires_in_ms": 600_000,
        "source": "engine",
    }
    return GateResolution(**{**base, **changes})


def _binding(op_id: str, effect: str) -> PlanBinding:
    return PlanBinding(op_id, "d", "person:one", "t1", "r", "g", effect, "plan")


async def _plan(
    op_id: str, effect: str, gate: Any
) -> tuple[EgPlanStore, Leases, str, PlanBinding]:
    leases = Leases()
    store = EgPlanStore(
        SimpleNamespace(control_leases=leases),
        lease_kind="arbora.plan",
        clock_ms=lambda: NOW,
    )
    binding = _binding(op_id, effect)
    return store, leases, await store.issue(binding, None, gate), binding


async def _consume(
    op_id: str, effect: str, gate: Any, *, own: bool, item: str | None = None
) -> Any:
    store, leases, ref, binding = await _plan(op_id, effect, gate)
    if item is not None:
        leases.rows[f"action_approval:{ref.split(':', 1)[1]}"]["status"] = item
    return await store.consume(ref, binding, own_confirmation=own)


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.9")
async def test_the_person_approves_an_agents_proposal() -> None:
    assert (
        await _consume("fleet.call", "destructive", _gate(), own=False, item="consumed")
        is None
    )
    refused = await _consume("fleet.call", "destructive", _gate(), own=False)
    assert refused.code == "APPROVAL_REQUIRED"
    # The refusal says who can approve and where.
    assert refused.details["approver_roles"] == [ROLE]
    assert refused.details["approval_id"].startswith("action_approval:")
    assert "approvals.decide" in refused.details["where"]


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.9")
async def test_the_persons_own_console_confirmation_approves_their_own_destructive_plan() -> (
    None
):
    assert await _consume("fleet.call", "destructive", _gate(), own=True) is None
    assert await _consume("deploy.manifest.apply", "admin", _gate(), own=True) is None


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.9")
@pytest.mark.parametrize(
    ("op_id", "effect", "gate", "item"),
    [
        ("orders.change", "write", _gate(gate_class="money_movement"), None),
        ("wallet.operate", "destructive", _gate(gate_class="money_movement"), None),
        ("fleet.call", "destructive", _gate(two_person=True), None),
        ("fleet.call", "destructive", _gate(), "revoked"),
        ("fleet.call", "write", _gate(), None),
    ],
    ids=["money", "money-destructive", "two-person", "denied", "not-destructive"],
)
async def test_the_own_confirmation_never_stands_for_money_two_persons_or_a_denial(
    op_id: str, effect: str, gate: Any, item: str | None
) -> None:
    refused = await _consume(op_id, effect, gate, own=True, item=item)
    assert refused is not None
    assert refused.code in {"APPROVAL_REQUIRED", "APPROVAL_DENIED"}


def _caller(**changes: Any) -> Any:
    facts: dict[str, Any] = {
        "principal": "person:one",
        "principal_kind": "human",
        "delegated": False,
        "credential_kind": "session",
        "mfa_at_ms": 1,
    }
    return SimpleNamespace(**{**facts, **changes})


@pytest.mark.spec("ARBORA-OPS-R918.9")
def test_an_agent_a_service_or_a_delegated_token_is_never_the_person(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time

    monkeypatch.setattr(time, "time", lambda: 1 / 1000 + 10)
    assert _console_ready(_caller(), Surface.CONSOLE) is True
    for imposter in (
        _caller(delegated=True),  # an agent using the person's delegated token
        _caller(principal_kind="service"),
        _caller(principal_kind="agent"),
        _caller(credential_kind="bearer"),
        _caller(mfa_at_ms=None),
    ):
        assert _console_ready(imposter, Surface.CONSOLE) is False
    assert _console_ready(_caller(), Surface.MCP) is False


# --------------------------------------------------- the single-operator re-auth


class Directory:
    def __init__(self, *humans: str, services: tuple[str, ...] = ()) -> None:
        self.rows = [
            {"principal_id": h, "kind": "human", "status": "active"} for h in humans
        ]
        self.rows += [
            {"principal_id": s, "kind": "service", "status": "active"} for s in services
        ]

    async def identity(
        self,
        client: Any,
        claims: Any,
        family: str,
        op: str,
        request: Any,
        *,
        expect: str,
    ) -> Any:
        assert (family, op, expect) == ("user", "list", "users")
        return self.rows


class Engine:
    def __init__(self) -> None:
        self.sent: list[tuple[str, dict[str, Any]]] = []

    async def _send(self, method: str, params: Any, graph: Any, **_k: Any) -> Any:
        self.sent.append((method, params))
        return True


def _context(
    monkeypatch: pytest.MonkeyPatch, directory: Any, **caller: Any
) -> tuple[Any, Any]:
    from tests.api._lane_double import EngineDouble, context

    leases = _ApprovalLeases()
    engine = EngineDouble(CreateNodeIfAbsent=lambda p: True)
    engine.control_leases = leases  # type: ignore[attr-defined]
    ctx = context(
        engine, monkeypatch, tenant="t1", services={"identity_admin": directory}
    )
    ctx.services["now_ms"] = lambda: NOW
    facts = {
        "principal": "person:one",
        "tenant": "t1",
        "roles": (ROLE,),
        "engine_claims": {"principal": "person:one"},
        "principal_kind": "human",
        "delegated": False,
        "credential_kind": "session",
        "mfa_at_ms": NOW - 1_000,
    }
    ctx.caller = SimpleNamespace(**{**facts, **caller})
    return ctx, (engine, leases)


class _ApprovalLeases:
    def __init__(self) -> None:
        self.row = {
            "lease_id": "action_approval:one",
            "kind": "action.approval",
            "status": "active",
            "revision": 1,
            "expires_at_ms": NOW + 60_000,
            "hard_expires_at_ms": NOW + 60_000,
            "grant": {
                "request_digest": "dg",
                "op_id": "orders.change",
                "proposer": "person:one",
                "gate_class": "money_movement",
                "approver_roles": [ROLE],
            },
        }

    async def get(self, *, tenant: str, lease_id: str) -> Any:
        return self.row

    async def transition(self, **request: Any) -> dict[str, Any]:
        self.row.update(status=request["to"], revision=2)
        return {"outcome": "applied"}


PARAMS = {
    "approval_id": "action_approval:one",
    "decision": "approved",
    "plan_digest": "dg",
    "reason": "ok",
}


def _decide(ctx: Any) -> Any:
    return _run(approvals.handle_approvals_decide(ctx, PARAMS, None))  # type: ignore[arg-type]


def _code(ctx: Any) -> str:
    with pytest.raises(OperationRefused) as refused:
        _decide(ctx)
    return refused.value.code


@pytest.mark.spec("ARBORA-OPS-R918.9")
def test_the_sole_operator_approves_their_own_money_proposal_after_a_fresh_sign_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, (engine, leases) = _context(
        monkeypatch, Directory("person:one", services=("svc:a",))
    )
    answer = _decide(ctx)
    assert answer["changed"] is True and answer["single_operator_reauth"] is True
    assert leases.row["status"] == "consumed"
    recorded = [call[0] for call in engine.sent if call[0] == "CreateNodeIfAbsent"]
    assert recorded == ["CreateNodeIfAbsent"]


@pytest.mark.spec("ARBORA-OPS-R918.9")
def test_a_two_person_tenant_a_stale_sign_in_and_a_forged_claim_refuse(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    two, (_e, leases) = _context(monkeypatch, Directory("person:one", "person:two"))
    assert _code(two) == "SELF_APPROVAL"
    stale, _ = _context(
        monkeypatch, Directory("person:one"), mfa_at_ms=NOW - 10_000_000
    )
    assert _code(stale) == "SELF_APPROVAL"
    unseen, _ = _context(monkeypatch, Directory("person:one"), mfa_at_ms=None)
    assert _code(unseen) == "SELF_APPROVAL"
    delegated, _ = _context(monkeypatch, Directory("person:one"), delegated=True)
    assert _code(delegated) == "SELF_APPROVAL"
    # A claim of the caller that it is the only operator changes nothing.
    forged, _ = _context(
        monkeypatch,
        Directory("person:one", "person:two"),
        engine_claims={
            "principal": "person:one",
            "single_operator": True,
            "roles": [ROLE],
        },
    )
    forged.caller.single_operator = True
    assert _code(forged) == "SELF_APPROVAL"
    # The directory is unreadable: fail closed.
    blind, _ = _context(monkeypatch, None)
    blind.services.pop("identity_admin")
    assert _code(blind) == "SELF_APPROVAL"
    assert leases.row["status"] == "active"


@pytest.mark.spec("ARBORA-OPS-R918.9")
def test_an_agent_proposal_is_approved_by_the_person_and_the_op_is_human_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, (_e, leases) = _context(monkeypatch, Directory("person:one", "person:two"))
    leases.row["grant"]["proposer"] = "agent:one"
    assert _decide(ctx)["single_operator_reauth"] is False
    op = next(o for o in approvals.operations() if o.id == "approvals.decide")
    assert op.principals is PrincipalRule.HUMAN_UNDELEGATED
