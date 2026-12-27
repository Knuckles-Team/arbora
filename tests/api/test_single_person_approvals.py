"""A fresh store is usable, and a deployment of one person works (ARBORA-OPS-R918.8, R918.9).

The first start seeds default approval rules once. One person approves an agent's
proposal, confirms their own destructive plan on the console, and re-authenticates to
approve their own money proposal only while they are the tenant's one human. An agent, a
service identity, a delegated token and a forged claim never count as that person.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import time
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.access.approval_decision import principal_fingerprint
from arbora.access.local_approval import LocalApprovalAuthority
from arbora.api.errors import _approval_details
from arbora.api.invoke import pipeline_authority
from arbora.api.invoke.approval_rules import default_rules, seed_default_rules
from arbora.api.invoke.attended import approval_factor
from arbora.api.invoke.gate_class import ALLOWED_BY_THE_HOST
from arbora.api.invoke.inner_calls import InnerPlan
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.pipeline_authority import _console_ready, approval_wait
from arbora.api.invoke.plan import EgPlanStore, PlanBinding
from arbora.api.invoke.plan_refusals import (
    ConfirmingPerson,
    PersonStanding,
    approval_id_for,
)
from arbora.api.invoke.steps import PlanConfirmation
from arbora.api.ops import approvals
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import PrincipalRule, Surface
from arbora.mcp_server.process_send import require_own
from arbora.security import anonymous
from arbora.security.local_access import ServedPage
from tests.api.approval_support import EngineLeases, approval_check, person_context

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
        if method == "BatchUpdate":
            return self.batch_update(
                msgpack.unpackb(params["operations_msgpack"], raw=False)
            )
        if method == "GetNodePropertiesBatch":
            return [[i, self.nodes.get(i)] for i in params["node_ids"]]
        if method == "ApprovalGateResolve":
            return self.resolve(params["request"]["operation"])
        raise AssertionError(method)

    def batch_update(self, operations: list[dict[str, Any]]) -> dict[str, Any]:
        """One transaction: a node that exists refuses the whole batch."""
        self.batches = getattr(self, "batches", 0) + 1
        ids = [op["id"] for op in operations]
        if len(set(ids)) != len(ids) or any(i in self.nodes for i in ids):
            raise RuntimeError("CONFLICT")
        for op in operations:
            assert op["op"] == "add_node"
            self.nodes[op["id"]] = dict(op["properties"])
        return {"errors": []}

    def resolve(self, op_id: str) -> dict[str, Any]:
        rules = [
            r
            for r in self.nodes.values()
            if r.get("type") == "ApprovalRule" and r["approvalActionKind"] == op_id
        ]
        if not rules:
            return {"gate": "unresolved"}
        return {
            "gate": "single",
            "gate_class": rules[0].get("approvalGateClass", "production_qa"),
            "approver_roles": [rules[0].get("approvalRequiredRole", ROLE)],
        }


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
    # The host allows this one to named people, so no second person approves it.
    assert destructive - set(rules) == set(ALLOWED_BY_THE_HOST)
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
    assert again == {"seeded": True, "written": 0, "kept": 0, "retry": False}
    assert graph.nodes[some]["approvalQuorum"] == 2
    assert gone not in graph.nodes


@pytest.mark.spec("ARBORA-OPS-R918.8")
def test_an_operation_a_later_version_adds_is_seeded_at_the_next_start() -> None:
    operations = list(get_registry())
    graph = Graph()
    later = default_rules("t1", operations)[0][1]["approvalActionKind"]
    older = [o for o in operations if o.id != later]
    _run(seed_default_rules(graph.send, "t1", older))
    assert later not in _rules(graph)
    # An older rule the operator removed stays removed; only the new operation arrives.
    removed = next(i for i in graph.nodes if i.startswith("approval-rule:default:"))
    del graph.nodes[removed]
    again = _run(seed_default_rules(graph.send, "t1", operations))
    assert again["written"] == 1 and later in _rules(graph)
    assert removed not in graph.nodes


class _Failing(Graph):
    """The gate question fails the first time, as an engine without it would."""

    def __init__(self) -> None:
        super().__init__()
        self.broken = True

    async def send(self, method: str, params: dict[str, Any]) -> Any:
        if method == "ApprovalGateResolve" and self.broken:
            raise RuntimeError("engine unavailable")
        return await super().send(method, params)


@pytest.mark.spec("ARBORA-OPS-R918.8")
def test_a_failed_read_stops_the_seed_loudly_and_is_retried(
    caplog: pytest.LogCaptureFixture,
) -> None:
    operations = list(get_registry())
    graph = _Failing()
    stopped = _run(seed_default_rules(graph.send, "t1", operations))
    assert stopped["seeded"] is False and stopped["retry"] is True
    assert graph.nodes == {}  # no default beside a rule it could not see, no marker
    assert any(r.levelname == "ERROR" for r in caplog.records)
    graph.broken = False
    assert _run(seed_default_rules(graph.send, "t1", operations))["seeded"] is True
    assert _rules(graph)


@pytest.mark.spec("ARBORA-OPS-R918.8")
def test_a_tenant_created_later_is_seeded_when_its_gate_is_first_read() -> None:
    from arbora.api.invoke.approval_seeding import TenantSeeds
    from arbora.api.invoke.gate_class import engine_gate_reader

    operations = list(get_registry())
    graphs: dict[str, Graph] = {}

    async def send(method: str, params: dict[str, Any], tenant: str) -> Any:
        require_own(method, params)
        return await graphs.setdefault(tenant, Graph()).send(method, params)

    read = engine_gate_reader(send, TenantSeeds(send, operations).ensure)
    answer = _run(read("deploy.manifest.apply", "later-tenant"))
    assert answer is not None and answer["approver_roles"] == [ROLE]
    assert set(graphs) == {"later-tenant"} and _rules(graphs["later-tenant"])
    # The seed ran once for the tenant, not at every read.
    count = len(graphs["later-tenant"].nodes)
    _run(read("deploy.manifest.apply", "later-tenant"))
    assert len(graphs["later-tenant"].nodes) == count


@pytest.mark.spec("ARBORA-OPS-R918.8")
def test_a_failed_seed_is_logged_and_tried_again_after_a_pause(
    caplog: pytest.LogCaptureFixture,
) -> None:
    from arbora.api.invoke.approval_seeding import SEED_PAUSE_S, TenantSeeds
    from arbora.api.invoke.gate_class import (
        STRICT_DEFAULT,
        engine_gate_reader,
        resolve_gate,
    )

    asked: list[str] = []
    written: list[str] = []

    async def send(method: str, params: dict[str, Any], tenant: str) -> Any:
        require_own(method, params)
        asked.append(method)
        if method == "ApprovalGateResolve":
            return {"gate": "unresolved"}
        if method == "GetNodePropertiesBatch":
            raise OSError("the engine did not answer")
        written.append(method)
        return True

    now = [100.0]
    seeds = TenantSeeds(send, list(get_registry()), clock=lambda: now[0])
    read = engine_gate_reader(send, seeds.ensure)
    for _ in range(3):
        gate = _run(resolve_gate(read, "deploy.manifest.apply", "t1"))
        assert gate == STRICT_DEFAULT
    # One attempt for the tenant, not one before every gate question, and it is on the log.
    assert asked.count("GetNodePropertiesBatch") == 1
    assert asked.count("ApprovalGateResolve") == 3
    assert [r for r in caplog.records if r.levelname == "ERROR"]
    assert written == []
    now[0] += SEED_PAUSE_S
    _run(resolve_gate(read, "deploy.manifest.apply", "t1"))
    assert asked.count("GetNodePropertiesBatch") == 2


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
    said = {"arguments": "{}"}
    return PlanBinding(op_id, "d", "person:one", "t1", "r", "g", effect, "plan", **said)


class Door:
    """One gated plan of ``person:one``, the people of the tenant and the check."""

    def __init__(
        self, op_id: str, effect: str, gate: Any, people: dict[str, tuple[str, ...]]
    ) -> None:
        self.leases = EngineLeases(lambda: NOW)
        self.gate, self.binding = gate, _binding(op_id, effect)

        async def reader(_op: str, _tenant: str) -> dict[str, Any]:
            answer = "two_person" if self.gate.two_person else "single"
            expires = self.gate.expires_in_ms
            origin = {True: "operator", False: "default"}[self.gate.by_operator]
            return {
                **self.gate.as_grant(),
                "gate": answer,
                "expires_in_ms": expires,
                "origin": origin,
            }

        self.reader = reader
        self.check = approval_check(self.leases, people, gate=reader)
        self.store = EgPlanStore(
            SimpleNamespace(control_leases=self.leases),
            lease_kind="arbora.plan",
            clock_ms=lambda: NOW,
            authority=self.check.authority,
            expected=lambda _tenant: self.check.expected,
        )

    async def propose(self) -> Door:
        self.ref = await self.store.issue(self.binding, None, self.gate)
        self.item = self.leases.rows[approval_id_for(self.ref)]
        return self

    async def decide(self, who: str, decision: str = "approved") -> Any:
        ctx = person_context(self.leases, self.check.host, who, ROLE, tenant="t1")
        params = {
            "approval_id": approval_id_for(self.ref),
            "decision": decision,
            "plan_digest": "d",
            "reason": "ok",
        }
        return await approvals.handle_approvals_decide(ctx, params, None)  # type: ignore[arg-type]

    async def confirm(
        self, *, own: bool = False, roles: tuple[str, ...] = (ROLE,), mfa: int = NOW
    ) -> Any:
        person = ConfirmingPerson(
            frozenset(roles),
            mfa,
            self.leases.by("person:one").transition,
            PersonStanding.CONSOLE,
        )
        return await self.store.consume(
            self.ref, self.binding, gate=self.gate, person=person if own else None
        )


ONE = {"person:one": (ROLE,), "person:none": ()}
TWO = {"person:one": (ROLE,), "person:two": (ROLE,)}


async def _door(
    op_id: str = "fleet.call",
    effect: str = "destructive",
    gate: Any = None,
    people: Any = None,
) -> Door:
    return await Door(op_id, effect, gate or _gate(), people or ONE).propose()


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.9")
@pytest.mark.spec("ARBORA-OPS-R918.15")
async def test_another_person_approves_and_the_plan_runs() -> None:
    door = await _door(people=TWO)
    refused = await door.confirm()
    assert refused.code == "APPROVAL_REQUIRED"
    # The refusal says who can approve and where.
    assert refused.details["approver_roles"] == [ROLE]
    assert refused.details["approval_id"] == approval_id_for(door.ref)
    assert "approvals.decide" in refused.details["where"]
    assert (await door.decide("person:two"))["single_operator_reauth"] is False
    assert await door.confirm() is None
    done = await door.store.approval_of(door.ref, door.binding, door.gate)
    assert (done.person, done.sole_approver) == ("person:two", False)


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.15")
@pytest.mark.parametrize("who", ["person:one", "arbora", "agent:other"])
async def test_a_closed_item_alone_is_no_approval(who: str) -> None:
    door = await _door()
    await door.leases.by(who).transition(
        tenant="t1",
        lease_id=approval_id_for(door.ref),
        expected_revision=1,
        to="consumed",
        idempotency_key="k",
    )
    refused = await door.confirm()
    assert refused.code == "APPROVAL_REQUIRED"
    assert refused.details["reason"] == "decider_unknown"
    assert door.leases.rows[door.ref]["status"] == "active"


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.15")
async def test_a_gate_that_changed_since_the_plan_refuses_it() -> None:
    door = await _door(people=TWO)
    await door.decide("person:two")
    door.gate = _gate(approver_roles=("legal",))
    refused = await door.confirm()
    assert refused.code == "PLAN_STALE"


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.15")
async def test_an_approver_who_left_before_the_use_no_longer_counts() -> None:
    door = await _door(people=TWO)
    await door.decide("person:two")
    door.check.directory.users[1]["roles"] = []
    refused = await door.confirm()
    assert refused.details["reason"] == "decider_not_approver"


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.9")
@pytest.mark.parametrize(
    ("op_id", "effect"),
    [("fleet.call", "destructive"), ("deploy.manifest.apply", "admin")],
)
async def test_the_persons_own_console_confirmation_approves_their_own_destructive_plan(
    op_id: str, effect: str
) -> None:
    door = await _door(op_id, effect)
    assert await door.confirm(own=True) is None
    # The engine names the person, and the plan is spent.
    assert door.item["decided_by"] == principal_fingerprint("person:one")
    again = await door.confirm(own=True)
    assert again.code == "PLAN_CONSUMED"
    done = await door.store.approval_of(door.ref, door.binding, door.gate)
    assert done.sole_approver is True


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.9")
async def test_the_own_confirmation_needs_a_role_the_gate_names() -> None:
    for roles in ((), ("viewer",), ("security-admin",)):
        refused = await (await _door()).confirm(own=True, roles=roles)
        assert refused.code == "APPROVAL_REQUIRED", roles
        assert refused.details["approver_roles"] == [ROLE]
    # Holding one of several named roles is enough.
    door = await _door(
        gate=_gate(approver_roles=(ROLE, "second")), people={"person:one": ("second",)}
    )
    assert await door.confirm(own=True, roles=("second",)) is None


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.9")
async def test_the_own_confirmation_needs_the_only_approver_and_a_fresh_sign_in() -> (
    None
):
    crowded = await (await _door(people=TWO)).confirm(own=True)
    assert crowded.details["reason"] == "another_approver_exists"
    stale = await (await _door()).confirm(own=True, mfa=NOW - 300_001)
    assert stale.details["reason"] == "second_factor_too_old"


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.9")
@pytest.mark.parametrize(
    ("op_id", "effect", "gate"),
    [
        ("orders.change", "write", _gate(gate_class="money_movement")),
        ("wallet.operate", "destructive", _gate(gate_class="money_movement")),
        ("fleet.call", "destructive", _gate(two_person=True)),
        ("fleet.call", "write", _gate()),
    ],
    ids=["money", "money-destructive", "two-person", "not-destructive"],
)
async def test_the_own_confirmation_never_stands_for_money_two_persons_or_a_denial(
    op_id: str, effect: str, gate: Any
) -> None:
    door = await _door(op_id, effect, gate)
    refused = await door.confirm(own=True)
    assert refused.code == "APPROVAL_REQUIRED"
    # A denial is final for the person's own confirmation too.
    denied = await _door()
    await denied.decide("person:one", "denied")
    refused = await denied.confirm(own=True)
    assert refused.code == "APPROVAL_DENIED"


def _held_call(door: Door, monkeypatch: pytest.MonkeyPatch, roles: Any) -> Any:
    """The call of the person who just confirmed the plan of ``door`` on the page."""
    from arbora.api.invoke.steps import PlanConfirmation

    monkeypatch.setattr(time, "time", lambda: NOW / 1000)

    async def bound(*_call: Any) -> PlanBinding:
        return door.binding

    monkeypatch.setattr(pipeline_authority, "bound_plan", bound)

    @contextlib.asynccontextmanager
    async def as_caller(caller: Any) -> Any:
        yield SimpleNamespace(control_leases=door.leases.by(caller.principal))

    services = SimpleNamespace(
        registry=SimpleNamespace(digest="g"),
        plans=door.store,
        gate_reader=door.reader,
        runtime=SimpleNamespace(as_caller=as_caller),
    )
    caller = _caller(
        credential_kind="bearer",
        confirmation=PlanConfirmation(door.ref, NOW),
        roles=roles,
        engine_claims={},
        tenant="t1",
        session=None,
    )
    return SimpleNamespace(
        op=get_registry().get("ops.backup"),
        arguments={"label": "before"},
        caller=caller,
        surface=Surface.CONSOLE,
        services=services,
        plan_ref=door.ref,
        inner=None,
    )


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.12.2")
async def test_the_own_confirmation_counts_before_the_plan_is_called_waiting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    door = await _door("ops.backup", "admin")
    call = _held_call(door, monkeypatch, (ROLE,))
    assert await approval_wait(call) is None
    assert door.leases.rows[door.ref]["status"] == "active"
    assert await door.confirm() is None
    assert (await door.confirm()).code == "PLAN_CONSUMED"


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.43")
async def test_a_plan_whose_rule_was_changed_ends_instead_of_waiting_for_good(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    door = await _door("ops.backup", "admin", people=TWO)
    call = _held_call(door, monkeypatch, ())
    call.surface, call.caller = Surface.MCP, _caller(tenant="t1", session=None)
    now: list[Any] = [None, replace(door.gate, by_operator=True), door.gate]

    async def rule(*_asked: Any) -> Any:
        return now[0]

    monkeypatch.setattr(pipeline_authority, "gate_of_plan", rule)
    told = []
    while now:
        refused: Any = await approval_wait(call)
        told.append((refused.code, refused.details["reason"]))
        now.pop(0)
    waits = ("APPROVAL_REQUIRED", "approval_pending")
    # A rule that can not be read changes nothing.
    assert told == [waits, ("PLAN_STALE", "the approval gate changed"), waits]


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.12.2")
async def test_a_plan_that_somebody_else_must_approve_stays_open(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    door = await _door("ops.backup", "admin", people=TWO)
    refused: Any = await approval_wait(_held_call(door, monkeypatch, (ROLE,)))
    assert refused.details["reason"] == "another_approver_exists"
    alone = await _door("ops.backup", "admin")
    refused = await approval_wait(_held_call(alone, monkeypatch, ("viewer",)))
    assert refused.details["reason"] == "approval_pending"
    # The other approver decides, and the same plan runs.
    await door.decide("person:two")
    assert await approval_wait(_held_call(door, monkeypatch, (ROLE,))) is None
    assert await door.confirm() is None


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-IDENTITY-R004.6")
@pytest.mark.parametrize("way", ["page", "secret", "stdio"])
@pytest.mark.parametrize(
    ("effect", "inner"),
    [("write", ""), ("destructive", ""), ("admin", ""), ("write", "destructive")],
)
async def test_without_sign_in_only_the_page_confirms_what_asks_for_a_person(
    monkeypatch: pytest.MonkeyPatch,
    way: str,
    effect: str,
    inner: str,
) -> None:
    """Also an ordinary write, which comes here only because a stored rule asks."""
    running = SimpleNamespace(
        page=ServedPage(4711, (4711,), full=False), serves=(4711).__eq__
    )
    monkeypatch.setattr(anonymous, "_ACCESS", running)
    door = Door("fleet.call", effect, _gate(), {"anonymous": ()})
    covered = InnerPlan(
        "fleet.call", "t", inner, "d", "files", "wipe", only_a_person=False, pays=False
    )
    text = covered.as_text() if inner else ""
    door.binding = replace(
        door.binding, principal="anonymous", inner=text, asked_at=anonymous.page_port()
    )
    records = door.check.records
    door.store._authority = LocalApprovalAuthority(None, records, key=b"k" * 32)
    await door.propose()
    call = _held_call(door, monkeypatch, ())
    caller = _caller(credential_kind="none", local_way=way, principal="anonymous")
    monkeypatch.setattr(pipeline_authority, "AnonymousCaller", SimpleNamespace)

    async def gate(*_asked: Any) -> Any:
        return door.gate  # which rules a covered call has is tested with the gates

    monkeypatch.setattr(pipeline_authority, "_gate_now", gate)
    held = SimpleNamespace(**{**vars(call.caller), **vars(caller)})
    call = SimpleNamespace(**{**vars(call), "caller": held})
    refused = await approval_wait(call)
    if way == "page":
        assert refused is None
        return
    assert refused is not None and refused.code == "APPROVAL_REQUIRED"
    assert refused.details["reason"] == "approval_pending"
    waits = approval_id_for(door.ref)
    shown = _approval_details(refused.details)
    assert shown["open_command"] == f"arbora open --port 4711 --approval {waits}"
    assert shown["console_url"] == f"/console/approve/{waits}"
    assert "the page of this arbora" in shown["next_step"]
    assert door.item["status"] == "active" and not records.rows


def _caller(**changes: Any) -> Any:
    facts: dict[str, Any] = {
        "principal": "person:one",
        "principal_kind": "human",
        "delegated": False,
        "credential_kind": "session",
        "local_way": "",
        "in_person": False,
        "mfa_at_ms": 1,
        "confirmation": None,
        "session": None,
    }
    return SimpleNamespace(**{**facts, **changes})


@pytest.mark.spec("ARBORA-OPS-R918.9")
def test_an_agent_a_service_or_a_delegated_token_is_never_the_person(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time

    monkeypatch.setattr(time, "time", lambda: 1 / 1000 + 10)
    assert _console_ready(_caller(), Surface.CONSOLE, "plan-1") is True
    for imposter in (
        _caller(delegated=True),  # an agent using the person's delegated token
        _caller(principal_kind="service"),
        _caller(principal_kind="agent"),
        _caller(credential_kind="bearer"),
        _caller(mfa_at_ms=None),
    ):
        assert _console_ready(imposter, Surface.CONSOLE, "plan-1") is False
    assert _console_ready(_caller(), Surface.MCP, "plan-1") is False


# --------------------------------------------------- the single-operator re-auth

ALONE: dict[str, tuple[str, ...]] = {"person:one": (ROLE,)}


async def _refusal(door: Door, who: str = "person:one", **facts: Any) -> str:
    return str((await _refused(door, who, **facts)).code)


async def _refused(door: Door, who: str, **facts: Any) -> Any:
    ctx = person_context(
        door.leases, door.check.host, who, ROLE, **{"tenant": "t1", **facts}
    )
    params = {
        "approval_id": approval_id_for(door.ref),
        "decision": "approved",
        "plan_digest": "d",
        "reason": "ok",
    }
    with pytest.raises(OperationRefused) as refused:
        await approvals.handle_approvals_decide(ctx, params, None)  # type: ignore[arg-type]
    assert door.item["status"] == "active"
    return refused.value


def _signed_in_for(approval_id: str, at_ms: int = NOW) -> dict[str, Any]:
    """A person of the provider who signed in again for one request on arbora's page."""
    given = PlanConfirmation("", at_ms, "acr=1", approval_id)
    return {"credential_kind": "bearer", "mfa_at_ms": None, "confirmation": given}


@pytest.mark.spec("ARBORA-OPS-R918.12.3")
async def test_the_only_approver_decides_after_a_sign_in_for_this_request() -> None:
    door = await _door()
    item = approval_id_for(door.ref)
    nothing = {**_signed_in_for(item), "confirmation": None}
    told = (await _refused(door, "person:one", **nothing)).details
    assert told["reason"] == "second_factor_too_old"
    assert told["console_url"] == f"/console/approve/{item}"
    assert "console_url" in told["next_step"]
    for given in (
        _signed_in_for("action_approval:another"),
        _signed_in_for(item, NOW - 300_001),
        _signed_in_for(item, NOW + 1),
    ):
        refused = await _refused(door, "person:one", **given)
        assert refused.details["reason"] == "second_factor_too_old"
    ctx = person_context(
        door.leases,
        door.check.host,
        "person:one",
        ROLE,
        **{"tenant": "t1", **_signed_in_for(item)},
    )
    params = {"approval_id": item, "decision": "approved"}
    params |= {"plan_digest": "d", "reason": "ok"}
    answer = await approvals.handle_approvals_decide(ctx, params, None)  # type: ignore[arg-type]
    assert answer["changed"] is True and answer["single_operator_reauth"] is True
    assert await door.confirm() is None


@pytest.mark.spec("ARBORA-OPS-R918.12.3")
async def test_a_sign_in_changes_nothing_beside_another_approver() -> None:
    door = await _door(people=TWO)
    refused = await _refused(
        door, "person:one", **_signed_in_for(approval_id_for(door.ref))
    )
    assert (refused.code, refused.details["reason"]) == (
        "SELF_APPROVAL",
        "another_approver_exists",
    )
    assert "console_url" not in refused.details


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
@pytest.mark.parametrize(
    ("named", "strong", "money", "counts"),
    [
        # A sign-in for a held plan names no approval.
        ("", False, False, False),
        ("a-1", False, False, True),
        ("a-2", True, False, False),
        ("a-1", False, True, False),
        ("", True, True, False),
        ("a-1", True, True, True),
    ],
)
def test_what_a_sign_in_on_the_page_counts_for(
    named: str, strong: bool, money: bool, counts: bool
) -> None:
    given = PlanConfirmation("p-1", 7, "pwd", named, strong)
    caller = _caller(credential_kind="bearer", confirmation=given)
    assert (approval_factor(caller, "a-1", money=money) == 7) is counts


async def _paying(**facts: str) -> tuple[Door, dict[str, Any]]:
    """An own payment, and the same person after a sign-in that proved two factors."""
    shown = json.dumps({"server": "shop", "tool": "buy", "arguments.amount": "5 EUR"})
    door = Door("fleet.call", "destructive", _gate(), ALONE)
    said = {"pays": "yes", "arguments": shown, **facts}
    door.binding = dataclasses.replace(door.binding, **said)
    await door.propose()
    given = _signed_in_for(approval_id_for(door.ref))
    proved = dataclasses.replace(given["confirmation"], second_factor=True)
    return door, {**given, "confirmation": proved}


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
@pytest.mark.parametrize("named", ["ARBORA_CONFIRM_ACR", "ARBORA_CONFIRM_AMR"])
async def test_the_only_person_pays_after_a_sign_in_that_proved_two_factors(
    named: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(named, "mfa")
    door, proved = await _paying()
    item = approval_id_for(door.ref)
    weak = {**proved, "confirmation": PlanConfirmation("", NOW, "pwd", item)}
    refused = await _refused(door, "person:one", **weak)
    assert refused.details["reason"] == "second_factor_too_old"
    assert refused.details["console_url"] == f"/console/approve/{item}"
    ctx = person_context(
        door.leases, door.check.host, "person:one", ROLE, **{"tenant": "t1", **proved}
    )
    params = {"approval_id": item, "decision": "approved"}
    params |= {"plan_digest": "d", "reason": "ok"}
    answer = await approvals.handle_approvals_decide(ctx, params, None)  # type: ignore[arg-type]
    assert answer["changed"] is True
    assert await door.confirm() is None


@pytest.mark.spec("ARBORA-OPS-R918.12.4")
async def test_a_payment_says_what_is_missing_before_a_sign_in_can_open_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    door, proved = await _paying()
    refused = await _refused(door, "person:one", **proved)
    assert refused.details["reason"] == "second_factor_not_set_up"
    assert "ARBORA_CONFIRM_ACR" in refused.details["next_step"]
    assert "console_url" not in refused.details
    monkeypatch.setenv("ARBORA_CONFIRM_ACR", "mfa")
    hidden = {"server": "shop", "tool": "buy"}
    for value in ("[NOT_SHOWN]", f"{'a' * 500} [9 more characters not shown]"):
        shown = json.dumps({**hidden, "arguments.amount": value})
        door, proved = await _paying(arguments=shown)
        refused = await _refused(door, "person:one", **proved)
        assert refused.details["reason"] == "payment_not_shown"
        assert "console_url" not in refused.details


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-IDENTITY-R009.3", "ARBORA-OPS-R918.27")
async def test_a_page_client_approves_only_for_the_person_whom_the_door_looked_up(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    door = await _door(people=TWO)
    monkeypatch.setattr(door.check.authority, "_provider", "idp")
    monkeypatch.setattr(door.check.authority, "_clients", frozenset({"page"}))
    page = {"credential_kind": "bearer", "client": "page", "mfa_at_ms": None}

    def session(person_id: str) -> Any:
        return SimpleNamespace(actor=SimpleNamespace(person_id=person_id))

    # The name alone proves nothing: a provider could write it into a token.
    for held in (None, session(""), session("person:one")):
        refused = await _refusal(door, "person:two", session=held, **page)
        assert refused == "APPROVAL_REQUIRED"
    known = {**page, "session": session("person:two")}
    ctx = person_context(
        door.leases, door.check.host, "person:two", ROLE, tenant="t1", **known
    )
    params = {"approval_id": approval_id_for(door.ref), "decision": "approved"}
    params |= {"plan_digest": "d", "reason": "ok"}
    await approvals.handle_approvals_decide(ctx, params, None)  # type: ignore[arg-type]
    assert await door.confirm() is None


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.9")
async def test_the_sole_operator_approves_their_own_money_proposal_after_a_fresh_sign_in() -> (
    None
):
    door = await _door("orders.change", "write", people=ALONE)
    answer = await door.decide("person:one")
    assert answer["changed"] is True and answer["single_operator_reauth"] is True
    (record,) = door.check.records.rows.values()
    assert record["type"] == "ApprovalReauth" and record["own_request"] is True
    assert await door.confirm() is None


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.9")
async def test_a_two_person_tenant_a_stale_sign_in_and_a_forged_claim_refuse() -> None:
    money = ("orders.change", "write", None)
    # ONE lists a second active person who is no approver: enough to refuse money.
    assert await _refusal(await _door(*money, ONE)) == "SELF_APPROVAL"
    stale = await _refusal(await _door(*money, ALONE), mfa_at_ms=NOW - 10_000_000)
    unseen = await _refusal(await _door(*money, ALONE), mfa_at_ms=None)
    bearer = await _refusal(await _door(*money, ALONE), credential_kind="bearer")
    assert {stale, unseen, bearer} == {"SELF_APPROVAL"}
    delegated = await _refusal(await _door(*money, ALONE), delegated=True)
    assert delegated == "APPROVAL_REQUIRED"
    # A claim of the caller that it is the only operator changes nothing.
    claims = {"principal": "person:one", "single_operator": True, "roles": [ROLE]}
    forged = await _refusal(await _door(*money, ONE), engine_claims=claims)
    assert forged == "SELF_APPROVAL"
    # The directory is unreadable: fail closed.
    blind = await _door(*money, ALONE)
    blind.check.directory.error = OSError("gone")
    assert await _refusal(blind) == "SELF_APPROVAL"


@pytest.mark.spec("ARBORA-OPS-R918.9")
def test_the_decision_operation_is_for_a_person_only() -> None:
    op = next(o for o in approvals.operations() if o.id == "approvals.decide")
    assert op.principals is PrincipalRule.HUMAN_UNDELEGATED
