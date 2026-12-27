"""Governance records are written by the process identity (ARBORA-OPS-R918.10).

The engine lets only its System identity write an approval receipt, a confirmation, a
re-authentication, a spent mark, a playbook run or an approval rule
(MEDULLA-IDENTITY-R760.8). The host therefore writes them on the service client after its
own role check, and a person changes a rule only through ``approvals.rules.set`` and
``approvals.rules.remove``. The engine is a double at the client boundary.
"""

from __future__ import annotations

import contextlib
import json
import time
from types import SimpleNamespace
from typing import Any

import msgpack
import pytest

from arbora.api.domain.agent_host.usage_ledger import USAGE_SCOPES
from arbora.api.invoke.action_class import shown_class
from arbora.api.invoke.bootstrap import deny_subject_access
from arbora.api.invoke.executor import prepare_executor
from arbora.api.invoke.gate_class import GateResolution
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.rule_kinds import replaced_rule
from arbora.api.invoke.rule_origin import rule_node_id
from arbora.api.ops import approval_rule_admin as admin
from arbora.api.ops import engine_calls, registry_factory
from arbora.api.ops.engine_calls import PROCESS_READ_SCOPE, PROCESS_SCOPE
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Executor
from arbora.deployment.config_generator import PROCESS_IDENTITY_ROLES
from arbora.knowledge import curator_scheduler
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


def _operators_rule_of(
    stored: dict[str, Any], current: list[str]
) -> dict[str, Any] | None:
    if not current:
        return None
    by = {"approvalRuleOrigin": "operator", "approvalRuleSetBy": "human:bob"}
    return stored | by


def stack(
    monkeypatch: pytest.MonkeyPatch, roles: tuple[str, ...], current: list[str]
) -> tuple[Any, EngineDouble, EngineDouble]:
    stored = {
        "type": "ApprovalRule",
        "approvalRequiredRole": current[0] if current else None,
    }
    read = lambda p: [[i, stored if current else None] for i in p["node_ids"]]  # noqa: E731
    caller_client = EngineDouble(GetNodePropertiesBatch=read)
    held = _operators_rule_of(stored, current)
    process_client = EngineDouble(
        BatchUpdate=True,
        GetNodePropertiesBatch=lambda p: [[i, held] for i in p["node_ids"]],
    )
    ctx = context(caller_client, monkeypatch, tenant="t1")
    ctx.caller = SimpleNamespace(
        tenant="t1", principal="human:ann", roles=roles, engine_claims={}
    )
    ctx.service_identity = False
    approvals = SimpleNamespace(missing_step=_approvers_of(ctx))
    ctx.operation_services = SimpleNamespace(
        runtime=Runtime(process_client), registry=get_registry(), approvals=approvals
    )
    return ctx, caller_client, process_client


def _approvers_of(ctx: Any) -> Any:
    """The directory of a tenant in which nobody holds the role ``nobody``."""

    async def missing_step(tenant: str, role: str) -> dict[str, str] | None:
        assert tenant == ctx.caller.tenant
        return {"reason": "approver_absent"} if role == "nobody" else None

    return missing_step


def batched(client: EngineDouble) -> list[dict[str, Any]]:
    """What the process wrote, all of it in one engine batch."""
    ((_, sent),) = [(s[0], s[1]) for s in client.sent if s[0] == "BatchUpdate"]
    return list(msgpack.unpackb(sent["operations_msgpack"], raw=False))


#: An ordinary write, for which arbora has no rule of its own, and one that has its default.
KIND = "preferences.set"
GRAVE = "policy.action_rules.remove"
SET = {
    "action_kind": KIND,
    "required_role": "ops",
    "quorum": 1,
    "gate_class": "production_qa",
    "expiry_ms": 3_600_000,
}


@pytest.mark.spec("ARBORA-OPS-R918.2.1")
@pytest.mark.parametrize("forged", ["origin", "approvalRuleOrigin", "set_by"])
def test_no_caller_says_who_wrote_a_rule(forged: str) -> None:
    with pytest.raises(ValueError, match=forged):
        admin.RuleSetParams.model_validate({**SET, forged: "default"})


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.10")
async def test_an_operator_sets_a_rule_and_the_write_is_the_process_identitys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, caller_client, process_client = stack(monkeypatch, ("operator",), [])
    out = await admin.handle_rule_set(ctx, SET, None)  # type: ignore[arg-type]
    assert out["value"]["rule"]["approvalRequiredRole"] == "ops"
    assert [sent[0] for sent in process_client.sent] == ["BatchUpdate"]
    written = {op["id"]: op["properties"] for op in batched(process_client)}
    rule = written[rule_node_id("t1", KIND)]
    assert rule["type"] == "ApprovalRule"
    # The rule names who wrote it.
    said = (rule["approvalRuleOrigin"], rule["approvalRuleSetBy"])
    assert said == ("operator", ctx.caller.principal)
    assert abs(rule["approvalRuleSetAtMs"] - time.time() * 1000) < 60_000
    # Nothing was written on the person's own client.
    assert not [s for s in caller_client.sent if s[0] == "BatchUpdate"]


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.10")
async def test_a_person_without_the_role_cannot_change_a_rule(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, _caller, process_client = stack(monkeypatch, ("viewer",), ["ops"])
    for handler, params in (
        (admin.handle_rule_set, SET),
        (admin.handle_rule_remove, {"action_kind": KIND}),
    ):
        with pytest.raises(OperationRefused) as refused:
            await handler(ctx, params, None)  # type: ignore[arg-type]
        assert refused.value.code == "POLICY_DENIED"
    assert not [s for s in process_client.sent if s[0] == "BatchUpdate"]


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.10")
async def test_an_approver_of_the_rule_without_the_operator_role_cannot_change_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx, _caller, process_client = stack(monkeypatch, ("ops",), ["ops"])
    for handler, params in (
        (admin.handle_rule_set, {**SET, "quorum": 1}),
        (admin.handle_rule_remove, {"action_kind": KIND}),
    ):
        with pytest.raises(OperationRefused) as refused:
            await handler(ctx, params, None)  # type: ignore[arg-type]
        assert refused.value.code == "POLICY_DENIED"
        assert refused.value.details["approver_roles"] == ["operator"]
    assert not [s for s in process_client.sent if s[0] == "BatchUpdate"]


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.10")
@pytest.mark.parametrize("kind", [KIND, GRAVE])
async def test_a_rule_that_is_taken_back_leaves_arboras_default(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    ctx, _caller, process_client = stack(monkeypatch, ("operator",), ["ops"])
    out = await admin.handle_rule_remove(ctx, {"action_kind": kind}, None)  # type: ignore[arg-type]
    rule, marker = batched(process_client)
    assert rule["id"] == rule_node_id("t1", kind)
    if kind == GRAVE:
        written = rule["properties"]
        assert (rule["op"], written["approvalRequiredRole"]) == ("add_node", "operator")
        assert written["approvalRuleOrigin"] == "default"
        assert "approvalRuleSetBy" not in written
    else:
        assert rule == {"op": "remove_node", "id": rule["id"]}
    assert out["value"]["above_every_bypass"] is False
    # The marker of the seed keeps the rule that went, the person and the time.
    kept = marker["properties"]
    assert json.loads(kept["approvalRuleTakenBack"])["approvalRuleSetBy"] == "human:bob"
    assert kept["approvalRuleTakenBackBy"] == "human:ann"


@pytest.mark.spec("ARBORA-OPS-R918.43")
@pytest.mark.parametrize("stored", [None, "default"])
async def test_only_a_rule_of_an_operator_can_be_taken_back(
    monkeypatch: pytest.MonkeyPatch, stored: str | None
) -> None:
    ctx, _caller, process_client = stack(monkeypatch, ("operator",), [])
    own = stored and {"type": "ApprovalRule", "approvalRuleOrigin": stored}
    process_client.answers["GetNodePropertiesBatch"] = lambda p: [
        [i, own] for i in p["node_ids"]
    ]
    with pytest.raises(OperationRefused) as refused:
        await admin.handle_rule_remove(ctx, {"action_kind": GRAVE}, None)  # type: ignore[arg-type]
    assert refused.value.code == "NOT_FOUND"
    assert not [s for s in process_client.sent if s[0] == "BatchUpdate"]


#: A rule that would lock everybody out or would have no effect, and what the refusal says.
NO_RULE = {
    "deciding": ("approvals.decide", "operator", "rule_would_close_the_way_back"),
    "ending the bypass": (
        "approvals.bypass.off",
        "operator",
        "rule_would_close_the_way_back",
    ),
    "setting under another role": (
        "approvals.rules.set",
        "ops",
        "only_operators_decide_about_rules",
    ),
    "taking back under another role": (
        "approvals.rules.remove",
        "ops",
        "only_operators_decide_about_rules",
    ),
    "a role that nobody holds": (
        KIND,
        "nobody",
        "nobody_could_approve_under_this_rule",
    ),
    "a read": ("approvals.list", "operator", "no_rule_applies_to_this"),
    "an unknown operation": ("preferences.sett", "operator", "no_rule_applies_to_this"),
    "a server without a tool": (
        "fleet.call:shop",
        "operator",
        "no_rule_applies_to_this",
    ),
}


@pytest.mark.spec("ARBORA-OPS-R918.43")
@pytest.mark.parametrize("case", NO_RULE)
async def test_no_rule_locks_everybody_out_or_has_no_effect(
    monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    kind, role, reason = NO_RULE[case]
    ctx, _caller, process_client = stack(monkeypatch, ("operator",), [])
    params = {**SET, "action_kind": kind, "required_role": role}
    with pytest.raises(OperationRefused) as refused:
        await admin.handle_rule_set(ctx, params, None)  # type: ignore[arg-type]
    said = (refused.value.code, refused.value.details["reason"])
    assert said == ("POLICY_DENIED", reason)
    assert not [s for s in process_client.sent if s[0] == "BatchUpdate"]


@pytest.mark.spec("ARBORA-OPS-R918.43")
def test_a_rule_for_two_people_can_not_be_set() -> None:
    """No decision holds two people, so nobody could approve under it or take it back."""
    with pytest.raises(ValueError, match="quorum"):
        admin.RuleSetParams.model_validate({**SET, "quorum": 2})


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
    gates = {KIND: _gate(two_person=two_person)}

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
        registry=get_registry(),
    )


def _op(op_id: str) -> Any:
    op = get_registry().get(op_id)
    assert op is not None
    return op


async def _plan(op_id: str, params: dict[str, Any], services: Any) -> Any:
    from arbora.api.invoke.pipeline_authority import _issue_plan
    from arbora.api.invoke.plan import PlanBinding

    binding = PlanBinding(op_id, "d", "human:ann", "t1", "r", "g", "write", "plan")
    await _issue_plan(
        _op(op_id), binding, params, services, SimpleNamespace(session=None)
    )
    return services.plans.issued[-1]


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.10")
async def test_a_two_person_rule_lowered_to_one_is_gated_by_the_rule_it_replaces() -> (
    None
):
    services = _services(two_person=True)
    gate = await _plan("approvals.rules.set", {**SET, "quorum": 1}, services)
    assert shown_class(gate.subject) == KIND and gate.two_person is True
    assert gate.source == "engine" and gate.approver_roles == ("ops",)
    assert gate.as_grant()["gate_subject"] == replaced_rule(KIND)
    removal = await _plan("approvals.rules.remove", {"action_kind": KIND}, services)
    assert shown_class(removal.subject) == KIND and removal.two_person is True


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R918.10")
async def test_a_single_person_installation_changes_its_one_person_rule_alone() -> None:
    services = _services(two_person=False)
    # Lowering nothing, naming the same role: no extra approval beyond the ordinary plan.
    gate = await _plan("approvals.rules.set", {**SET, "quorum": 1}, services)
    assert gate.subject == "" and gate.source != "engine"
    # A new rule on an operation with none is a first choice, not a weakening.
    fresh = await _plan(
        "approvals.rules.set", {**SET, "action_kind": "memory.write"}, services
    )
    assert fresh.subject == ""
    # A quorum-1 rule still weakens by another role, and its own approver (the operator
    # alone, by the single-person re-authentication of R918.9) stands for it.
    weaker = await _plan(
        "approvals.rules.set", {**SET, "required_role": "anyone"}, services
    )
    assert shown_class(weaker.subject) == KIND and weaker.two_person is False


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


@pytest.mark.spec("ARBORA-OPS-R918.43")
@pytest.mark.parametrize("kind", [GRAVE, "fleet.call:shop:erase"])
@pytest.mark.parametrize("loose", [True, False])
async def test_a_first_rule_that_asks_less_than_the_default_waits_for_an_operator(
    kind: str, loose: bool
) -> None:
    """Without a stored rule the default stands there, and that is what is loosened."""
    role = {True: "ops", False: "operator"}[loose]
    asked = {**SET, "action_kind": kind, "required_role": role}
    gate = await _plan("approvals.rules.set", asked, _services(two_person=False))
    if loose:
        assert (gate.source, gate.approver_roles) == ("builtin", ("operator",))
        assert shown_class(gate.subject) == kind
    else:
        assert gate.subject == ""


@pytest.mark.spec("ARBORA-OPS-R918.16")
def test_a_deployment_covers_each_operation_that_writes_a_record(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The service identity holds the scope that each of these operations runs with."""
    declared = _declared(monkeypatch)
    writers = {
        "approvals.receipt.issue",
        "approvals.receipt.spend",
        "approvals.step.admit",
        "approvals.step.report",
        "order.proposal.confirm",
    }
    for op_id in writers:
        assert declared[op_id].executor_scopes == {PROCESS_SCOPE}, op_id
    assert {PROCESS_SCOPE, PROCESS_READ_SCOPE} <= set(PROCESS_IDENTITY_ROLES)


@pytest.mark.spec("ARBORA-OPS-R918.17")
def test_the_role_list_covers_all_work_of_the_service_identity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    needed: set[str] = set(USAGE_SCOPES)
    for op in _declared(monkeypatch).values():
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
    assert "identity:delegate" not in PROCESS_IDENTITY_ROLES


def _declared(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Every declared operation, also those that the registry leaves out by this rule."""
    monkeypatch.setattr(registry_factory, "refuses_everybody", lambda _op: False)
    return {op.id: op for op in registry_factory.get_registry()}


async def _admits_nobody(op: Any) -> bool:
    """Whether the admission of a served arbora refuses this operation to every caller."""

    async def served_check(caller: Any, subject: str) -> bool:
        return await deny_subject_access(None, caller, subject)

    caller: Any = SimpleNamespace(tenant="acme", principal="ann")
    runtime: Any = SimpleNamespace(
        service_scopes=frozenset(op.executor_scopes),
        check_subject_access=served_check,
    )
    return await prepare_executor(op, {}, caller, runtime) is not None


@pytest.mark.spec("ARBORA-OPS-R918.16")
async def test_what_the_admission_refuses_to_everybody_is_not_offered(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The admission says it, so a new operation of this kind needs no list."""
    offered = {op.id for op in get_registry()}
    declared = _declared(monkeypatch)
    refused = {name for name, op in declared.items() if await _admits_nobody(op)}
    assert refused, "no operation of this kind is declared any more"
    assert declared.keys() - offered == refused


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
