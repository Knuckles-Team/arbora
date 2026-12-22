"""Governance records are written by the process identity (ARBORA-OPS-R918.10).

The engine lets only its System identity write an approval receipt, a confirmation, a
re-authentication, a spent mark, a playbook run or an approval rule
(MEDULLA-IDENTITY-R760.8). The host therefore writes them on the service client after its
own role check, and a person changes a rule only through ``approvals.rules.set`` and
``approvals.rules.remove``. The engine is a double at the client boundary.
"""

from __future__ import annotations

import contextlib
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.access import approval_leases
from arbora.api.domain.agent_host.usage_ledger import USAGE_SCOPES
from arbora.api.invoke.approval_rules import rule_node_id
from arbora.api.invoke.bootstrap import deny_subject_access
from arbora.api.invoke.executor import prepare_executor
from arbora.api.invoke.gate_class import GateResolution
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import approval_rule_admin as admin
from arbora.api.ops import engine_calls
from arbora.api.ops.engine_calls import PROCESS_READ_SCOPE, PROCESS_SCOPE
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Executor, SubjectSource
from arbora.deployment.config_generator import PROCESS_IDENTITY_ROLES
from arbora.knowledge import curator_scheduler
from arbora.mcp_server.served_engine import ServedEngine
from arbora.security.actor_context import ActorContext
from arbora.security.session import GraphSession, use_session
from tests.api._lane_double import EngineDouble, context


class Runtime:
    """``BoundOperationRuntime.as_service``: hands out the process identity's client."""

    def __init__(self, client: EngineDouble) -> None:
        self.client = client
        self.scopes: list[frozenset[str]] = []

    @contextlib.asynccontextmanager
    async def as_service(self, tenant: str, *, required_scopes: frozenset[str]):  # type: ignore[no-untyped-def]
        self.scopes.append(required_scopes)
        yield self.client


def stack(
    monkeypatch: pytest.MonkeyPatch, roles: tuple[str, ...], current: list[str]
) -> tuple[Any, EngineDouble, EngineDouble]:
    stored = {
        "type": "ApprovalRule",
        "approvalRequiredRole": current[0] if current else None,
    }
    read = lambda p: [[i, stored if current else None] for i in p["node_ids"]]  # noqa: E731
    caller_client = EngineDouble(GetNodePropertiesBatch=read)
    process_client = EngineDouble(
        AddNode=True,
        RemoveNode=True,
        CreateNodeIfAbsent=True,
    )
    ctx = context(caller_client, monkeypatch, tenant="t1")
    ctx.caller = SimpleNamespace(
        tenant="t1", principal="human:ann", roles=roles, engine_claims={}
    )
    ctx.service_identity = False
    ctx.operation_services = SimpleNamespace(runtime=Runtime(process_client))
    return ctx, caller_client, process_client


SET = {
    "action_kind": "restart.service",
    "required_role": "ops",
    "quorum": 1,
    "gate_class": "production_qa",
    "expiry_ms": 3_600_000,
}


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.10")
async def test_an_operator_sets_a_rule_and_the_write_is_the_process_identitys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, caller_client, process_client = stack(monkeypatch, ("operator",), [])
    out = await admin.handle_rule_set(ctx, SET, None)  # type: ignore[arg-type]
    assert out["value"]["rule"]["approvalRequiredRole"] == "ops"
    methods = sorted(sent[0] for sent in process_client.sent)
    assert methods == ["AddNode", "CreateNodeIfAbsent"]
    written = {
        s[1]["node_id"]: msgpack.unpackb(s[1]["properties_msgpack"], raw=False)
        for s in process_client.sent
        if s[0] in {"AddNode", "CreateNodeIfAbsent"}
    }
    assert written[rule_node_id("t1", "restart.service")]["type"] == "ApprovalRule"
    # Nothing was written on the person's own client.
    assert not [
        s for s in caller_client.sent if s[0] in {"AddNode", "CreateNodeIfAbsent"}
    ]


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.10")
async def test_a_person_without_the_role_cannot_change_a_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, _caller, process_client = stack(monkeypatch, ("viewer",), ["ops"])
    for handler, params in (
        (admin.handle_rule_set, SET),
        (admin.handle_rule_remove, {"action_kind": "restart.service"}),
    ):
        with pytest.raises(OperationRefused) as refused:
            await handler(ctx, params, None)  # type: ignore[arg-type]
        assert refused.value.code == "POLICY_DENIED"
    assert not [s for s in process_client.sent if s[0] in {"AddNode", "RemoveNode"}]


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.10")
async def test_an_approver_of_the_rule_without_the_operator_role_cannot_change_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, _caller, process_client = stack(monkeypatch, ("ops",), ["ops"])
    for handler, params in (
        (admin.handle_rule_set, {**SET, "quorum": 1}),
        (admin.handle_rule_remove, {"action_kind": "restart.service"}),
    ):
        with pytest.raises(OperationRefused) as refused:
            await handler(ctx, params, None)  # type: ignore[arg-type]
        assert refused.value.code == "POLICY_DENIED"
        assert refused.value.details["approver_roles"] == ["operator"]
    assert not [s for s in process_client.sent if s[0] in {"AddNode", "RemoveNode"}]


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.10")
async def test_an_operator_removes_a_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx, _caller, process_client = stack(monkeypatch, ("operator",), ["ops"])
    await admin.handle_rule_remove(ctx, {"action_kind": "restart.service"}, None)  # type: ignore[arg-type]
    removed = [s[1]["node_id"] for s in process_client.sent if s[0] == "RemoveNode"]
    assert removed == [rule_node_id("t1", "restart.service")]


def _gate(
    *,
    two_person: bool,
    role: str = "ops",
    cls: str = "production_qa",
    expiry: int = 3_600_000,
) -> GateResolution:
    return GateResolution(cls, (role,), expiry, "engine", two_person=two_person)


@pytest.mark.spec("ARBORA-OPS-R918.10")
@pytest.mark.parametrize(
    ("existing", "change", "weaker"),
    [
        (_gate(two_person=True), {"role": "ops", "quorum": 1}, True),
        (_gate(two_person=True), {"role": None, "quorum": 1}, True),
        (_gate(two_person=False), {"role": "other", "quorum": 1}, True),
        (
            _gate(two_person=False, cls="legal_filing"),
            {"role": "ops", "quorum": 1, "gate_class": "production_qa"},
            True,
        ),
        (
            _gate(two_person=False, expiry=60_000),
            {"role": "ops", "quorum": 1, "expiry_ms": 120_000},
            True,
        ),
        (_gate(two_person=False), {"role": None, "quorum": 1}, False),
        (_gate(two_person=False), {"role": "ops", "quorum": 2}, False),
        (
            _gate(two_person=True),
            {"role": "ops", "quorum": 2, "expiry_ms": 60_000},
            False,
        ),
        (
            _gate(two_person=False),
            {"role": "ops", "quorum": 1, "gate_class": "legal_filing"},
            False,
        ),
        (
            GateResolution("legal_filing", ("action-approvers",), 600_000, "default"),
            {"role": "ops", "quorum": 1},
            False,
        ),
    ],
)
def test_only_a_less_strict_replacement_weakens_a_rule(
    existing: GateResolution, change: dict[str, Any], weaker: bool
) -> None:
    assert (
        admin.weakens(
            existing,
            role=change["role"],
            quorum=change["quorum"],
            gate_class=change.get("gate_class"),
            expiry_ms=change.get("expiry_ms"),
        )
        is weaker
    )


class _Plans:
    def __init__(self) -> None:
        self.issued: list[Any] = []

    async def issue(self, binding: Any, params: Any, gate: Any) -> str:
        self.issued.append(gate)
        return "arbora_plan:x"


def _services(two_person: bool) -> Any:
    gates = {"restart.service": _gate(two_person=two_person)}

    async def reader(op_id: str, tenant: str) -> Any:
        found = gates.get(op_id)
        if found is None:
            return None
        return {
            "gate_class": found.gate_class,
            "approver_roles": list(found.approver_roles),
            "expires_in_ms": found.expires_in_ms,
            "two_person": found.two_person,
        }

    return SimpleNamespace(
        gate_reader=reader,
        plans=_Plans(),
        registry=SimpleNamespace(digest="d"),
    )


def _op(op_id: str) -> Any:
    op = get_registry().get(op_id)
    assert op is not None
    return op


async def _plan(op_id: str, params: dict[str, Any], services: Any) -> Any:
    from arbora.api.invoke.pipeline_authority import _issue_plan
    from arbora.api.invoke.plan import PlanBinding

    binding = PlanBinding(op_id, "d", "human:ann", "t1", "r", "g", "write", "plan")
    await _issue_plan(_op(op_id), binding, params, services)
    return services.plans.issued[-1]


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.10")
async def test_a_two_person_rule_lowered_to_one_is_gated_by_the_rule_it_replaces() -> (
    None
):
    services = _services(two_person=True)
    gate = await _plan("approvals.rules.set", {**SET, "quorum": 1}, services)
    assert gate.subject == "restart.service" and gate.two_person is True
    assert gate.source == "engine" and gate.approver_roles == ("ops",)
    assert gate.as_grant()["gate_subject"] == "restart.service"
    removal = await _plan(
        "approvals.rules.remove", {"action_kind": "restart.service"}, services
    )
    assert removal.subject == "restart.service" and removal.two_person is True


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.10")
async def test_a_single_person_installation_changes_its_one_person_rule_alone() -> None:
    services = _services(two_person=False)
    # Lowering nothing, naming the same role: no extra approval beyond the ordinary plan.
    gate = await _plan("approvals.rules.set", {**SET, "quorum": 1}, services)
    assert gate.subject == "" and gate.source != "engine"
    # A new rule on an operation with none is a first choice, not a weakening.
    fresh = await _plan(
        "approvals.rules.set", {**SET, "action_kind": "new.op"}, services
    )
    assert fresh.subject == ""
    # A quorum-1 rule still weakens by another role, and its own approver (the operator
    # alone, by the single-person re-authentication of R918.9) stands for it.
    weaker = await _plan(
        "approvals.rules.set", {**SET, "required_role": "anyone"}, services
    )
    assert weaker.subject == "restart.service" and weaker.two_person is False


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.10")
async def test_a_plan_issued_as_a_plain_edit_is_stale_once_the_rule_would_make_it_a_weakening() -> (
    None
):
    from arbora.api.invoke.pipeline_authority import _subject_changed
    from arbora.api.invoke.plan import PlanBinding

    plain = _services(two_person=False)
    params = {**SET, "quorum": 1}
    binding = PlanBinding(
        "approvals.rules.set", "d", "human:ann", "t1", "r", "g", "write", "plan"
    )

    async def validate(plan_ref: str, bound: Any) -> Any:
        return {"grant": {}}, None

    plain.plans.validate = validate
    assert (
        await _subject_changed(_op("approvals.rules.set"), binding, params, "p", plain)
        is None
    )
    # The rule became two-person after the plan was issued.
    tightened = _services(two_person=True)
    tightened.plans.validate = validate
    stale = await _subject_changed(
        _op("approvals.rules.set"), binding, params, "p", tightened
    )
    assert stale is not None and stale.code == "PLAN_STALE"


@pytest.mark.spec("ARBORA-OPS-R918.10")
def test_the_rule_operations_are_registered_human_undelegated() -> None:
    registry = get_registry()
    for op_id in ("approvals.rules.set", "approvals.rules.remove"):
        op = registry.get(op_id)
        assert op is not None
        assert op.principals.name == "HUMAN_UNDELEGATED"


@pytest.mark.spec("ARBORA-OPS-R918.16")
def test_a_deployment_covers_each_operation_that_writes_a_record() -> None:
    """The service identity holds the scope that each of these operations runs with."""
    writers = {
        "approvals.receipt.issue",
        "approvals.receipt.spend",
        "approvals.rules.set",
        "approvals.rules.remove",
        "approvals.step.admit",
        "approvals.step.report",
        "order.proposal.confirm",
    }
    for op_id in writers:
        op = get_registry().get(op_id)
        assert op.executor_scopes == {PROCESS_SCOPE}, op_id
    assert {PROCESS_SCOPE, PROCESS_READ_SCOPE} <= set(PROCESS_IDENTITY_ROLES)


@pytest.mark.spec("ARBORA-OPS-R918.17")
def test_the_role_list_covers_all_work_of_the_service_identity() -> None:
    needed: set[str] = set(USAGE_SCOPES)
    for op in get_registry():
        if op.executor == Executor.SERVICE:
            needed |= op.executor_scopes
    assert needed <= set(PROCESS_IDENTITY_ROLES)
    # The process can propose an order and never approve a live one.
    assert "finance:approve-live-order" not in PROCESS_IDENTITY_ROLES


@pytest.mark.spec("ARBORA-OPS-R918.17")
def test_the_role_list_does_not_let_the_process_curate() -> None:
    curation = curator_scheduler._LOOPS_SCOPES | curator_scheduler._CURATE_SCOPES
    assert curation == {"agent:loop-write", "knowledge:curate"}
    assert not curation & set(PROCESS_IDENTITY_ROLES)


@pytest.mark.spec("ARBORA-OPS-R918.17")
def test_the_role_list_never_lets_the_process_act_for_a_person() -> None:
    from arbora.a2a.run_delegation import DELEGATE_SCOPE

    assert DELEGATE_SCOPE not in PROCESS_IDENTITY_ROLES


class _Pool:
    """Records who sends each create, and answers as the engine does for one key."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []
        self.by_key: dict[str, bool] = {}

    async def connected_client(self, context: Any, graph: str) -> Any:
        async def send(
            _method: str, params: Any, _graph: str, *, idempotency_key: str
        ) -> bool:
            created = not any(node == params["node_id"] for _, _, node in self.sent)
            answer = self.by_key.setdefault(idempotency_key, created)
            self.sent.append((context.principal, context.tenant, params["node_id"]))
            return answer

        return SimpleNamespace(
            _send=send,
            graph_name=graph,
            use_verified_context=lambda _claims: contextlib.nullcontext(),
        )


def _session(actor_id: str) -> GraphSession:
    actor = ActorContext(actor_id=actor_id, tenant_id="t1", authenticated=True)
    return GraphSession(
        actor=actor,
        tenant="t1",
        graph="g",
        scopes=frozenset({"kg:write"}),
        audience="a",
        policy_version="v1",
    )


@pytest.mark.spec("ARBORA-OPS-R918.16")
def test_the_process_writes_the_spent_mark_of_a_persons_action_once() -> None:
    pool = _Pool()
    engine = ServedEngine(pool, door_session=lambda: _session("arbora"))
    with use_session(_session("human:ann")):
        spent = [approval_leases._spend(engine, "l1", "d", 1) for _ in range(2)]
    assert spent == [True, False]
    assert {(who, tenant) for who, tenant, _ in pool.sent} == {("arbora", "t1")}


#: The operations that the service identity executes on the caller's own tenant. Their own
#: check of the approval is not complete, so a served arbora refuses each one.
ON_THE_OWN_TENANT = {
    "approvals.receipt.issue",
    "approvals.receipt.spend",
    "approvals.rules.remove",
    "approvals.rules.set",
    "approvals.step.admit",
    "approvals.step.report",
    "decide.commit",
    "harness.evolution.adopt",
    "maintenance.paper_shortfall.run",
    "order.proposal.confirm",
}


@pytest.mark.spec("ARBORA-OPS-R918.16")
async def test_each_operation_on_the_own_tenant_is_listed_and_refused() -> None:
    """A new operation of this kind has to be put on the list here on purpose."""
    found = {
        op.id: op
        for op in get_registry()
        if op.executor is Executor.SERVICE
        and op.subject is not None
        and op.subject.source is SubjectSource.CALLER_TENANT
    }
    assert set(found) == ON_THE_OWN_TENANT

    async def served_check(caller: Any, subject: str) -> bool:
        return await deny_subject_access(None, caller, subject)

    caller = SimpleNamespace(tenant="acme", principal="ann")
    for op in found.values():
        runtime = SimpleNamespace(
            service_scopes=frozenset(op.executor_scopes),
            check_subject_access=served_check,
        )
        answer = await prepare_executor(op, {}, caller, runtime)
        assert answer is not None and answer.code == "SUBJECT_ACCESS_DENIED", op.id


@pytest.mark.spec("ARBORA-IDENTITY-R051")
async def test_a_callers_key_stays_its_own_when_arbora_sends_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The engine sees one principal for everybody, so the key carries the caller."""
    keys: list[str | None] = []

    async def send(*_args: Any, key: str | None) -> None:
        keys.append(key)

    monkeypatch.setattr(engine_calls, "send_on_client", send)
    ctx, _caller_client, _process_client = stack(monkeypatch, (), [])
    ctx.idempotency_key = "same"
    for person in ("human:ann", "human:ann", "human:bob"):
        ctx.caller.principal = person
        await engine_calls.engine_send_as_process(
            ctx, "RevokeCapacity", {}, scope="capacity:admin", idempotent=True
        )
    await engine_calls.engine_send_as_process(ctx, "AddNode", {})
    ann, again, bob, plain = keys
    assert ann == again != bob
    assert bob is not None and "human" not in bob
    assert plain is None
