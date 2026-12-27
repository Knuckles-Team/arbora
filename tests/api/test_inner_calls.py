"""One approval covers its operation and the one call that this makes (ARBORA-OPS-R918.20).

The real pipeline, handlers and approval check run; only the engine's leases, its directory
and the connector itself are doubles.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from typing import Any

import pytest

from arbora.access.bypass_approvals import BypassApprovals
from arbora.api.invoke.action_class import action_class
from arbora.api.invoke.executor import BoundOperationRuntime
from arbora.api.invoke.gate_class import current_gate
from arbora.api.invoke.inner_calls import InnerPlan, gate_key, nested_key
from arbora.api.invoke.open_calls import OpenCalls
from arbora.api.invoke.plan import EgPlanStore
from arbora.api.invoke.plan_refusals import approval_id_for
from arbora.api.ops import agent_library, finance, fleet, operator_surface
from arbora.api.ops.approval_rule_admin import RuleSetParams
from arbora.api.ops.inner_calls import INNER_CALLS
from arbora.api.ops.registry_factory import get_registry
from arbora.api.registry import Confirm, Effect, Registry
from arbora.core.connector_calls import bound_tool
from tests.access.bypass_support import switch_in
from tests.api._journal_items import PROCESS_CLAIMS, JournalItems
from tests.api._support import make_verified_caller, service_session
from tests.api.approval_support import EngineLeases, approval_check, person_context
from tests.api.test_agent_library_ops import FakeLibrary
from tests.api.test_approvals_served import Clock, _decide
from tests.api.test_invoke_contract import FixtureRuntime, run, setup_services
from tests.api.test_invoke_governance import fleet_decision

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.20")

RULE = {
    "gate_class": "publishing",
    "approver_roles": ["editors"],
    "expires_in_ms": 60_000,
    "origin": "default",
}
SCOPES = frozenset(
    {"work:write", "work:execute", "fleet:invoke", "example:write", "finance:read"}
    | {"finance:propose-order", "arbora:discover", "mcp:delegate", "registry:read"}
)
CREATE = {"definition": {"name": "weekly report"}}
TOOL = "fleet.call:business-process:create"
BYPASS = {f"approvals.bypass.{word}" for word in ("get", "on", "off")}


class _Runtime(FixtureRuntime):
    """Runs the real handlers; ``bindings`` holds the connector."""

    service_scopes = SCOPES

    def __init__(self, leases: EngineLeases, bindings: dict[str, Any]) -> None:
        super().__init__()
        self.leases, self.bindings = leases, bindings

    @asynccontextmanager
    async def as_caller(self, supplied: Any) -> Any:
        yield SimpleNamespace(control_leases=self.leases)

    @asynccontextmanager
    async def as_service(self, tenant: str, *, required_scopes: Any) -> Any:
        yield SimpleNamespace(control_leases=self.leases)

    async def dispatch(self, op: Any, params: Any, context: Any) -> Any:
        self.calls.append(op.id)
        return await BoundOperationRuntime.dispatch(self, op, params, context)  # type: ignore[arg-type]


class _Connector:
    """The fleet gateway: what reached a connector, and how it answers."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str, Any]] = []
        self.references: list[str] = []
        self.failure: Exception | None = None
        self.answer: dict[str, Any] = {"created": True, "mode": "paper"}

    async def call(
        self, _caller: Any, server: str, tool: str, arguments: Any, **facts: Any
    ) -> Any:
        self.sent.append((server, tool, arguments))
        self.references.append(facts["approval_ref"])
        if self.failure is not None:
            raise self.failure
        return self.answer


class _Host:
    """One arbora whose engine names ``rules`` and holds no action for trusted."""

    def __init__(
        self,
        rules: Mapping[str, Any],
        effects: Mapping[str, Effect] | None = None,
        clients: frozenset[str] = frozenset(),
        bypass_folder: Path = Path("/nonexistent"),
        *,
        built_in: bool = False,
        people: Mapping[str, tuple[str, ...]] = MappingProxyType({}),
        **bindings: Any,
    ) -> None:
        self.rules, self.effects = dict(rules), dict(effects or {})
        self.connector, clock = _Connector(), Clock()
        self.leases = EngineLeases(clock)
        self.items = JournalItems(clock)
        self.trusted = True
        self.definition = "first"
        #: What the gateway says of the called tool while the bypass is on.
        self.only_a_person = False
        self.pays = False
        self.secret_arguments: frozenset[str] | None = None
        self.plain_arguments: frozenset[str] = frozenset()
        self.asker: dict[str, Any] = {}

        async def reader(name: str, _tenant: str) -> Any:
            return self.rules.get(name)

        async def verdict(_name: str, _tenant: str, _irreversible: bool) -> str:
            return "allow" if self.trusted else "require_confirmation"

        async def decide(_op: Any, params: Any, _caller: Any) -> Any:
            effect = self.effects.get(params["tool"], Effect.WRITE)
            gated = effect is Effect.DESTRUCTIVE
            confirm = Confirm.PLAN if gated else Confirm.NONE
            return fleet_decision(
                effect=effect,
                confirm=confirm,
                required_scopes=frozenset(),
                built_in_rule=built_in & gated,
                only_a_person=self.only_a_person,
                pays=self.pays,
                definition=self.definition,
                secret_arguments=self.secret_arguments,
                plain_arguments=self.plain_arguments,
            )

        wanted = {"fleet.call", "agents.library.delete", *BYPASS, *INNER_CALLS}
        ops = [op for op in get_registry() if op.id in wanted]
        services, _, self.audit, self.journal, _ = setup_services(
            registry=Registry(ops),
            gate_reader=reader,
            autonomy=verdict,
            fleet_effect=decide,
            external_effect_operations=frozenset(wanted),
            native_idempotency=frozenset(),
        )
        self.runtime = _Runtime(
            self.leases, {"fleet_gateway": self.connector, **bindings}
        )
        check = approval_check(
            self.leases,
            {"person:ed": ("editors", "operator"), **people},
            gate=reader,
            plan_lease_kind="fixture.plan",
            clients=clients,
        )
        self.bypass = check.host.bypass = BypassApprovals(
            switch_in(bypass_folder, clock), check.authority, clock_ms=clock
        )
        self.check, self.clock = check, clock
        self.services = replace(services, approvals=check.host, runtime=self.runtime)
        self.host, self.records = check.host, check.records
        self.restart()

    def restart(self) -> None:
        """Arbora starts again: only what the engine holds is still there."""
        plans = EgPlanStore(
            SimpleNamespace(control_leases=self.leases),
            bypass=self.bypass,
            open_calls=OpenCalls(self.items.client, lambda: PROCESS_CLAIMS),
            lease_kind="fixture.plan",
            seal_key=b"x" * 32,
            clock_ms=self.clock,
            authority=self.check.authority,
            expected=lambda _tenant: self.check.expected,
        )
        self.services = replace(self.services, plans=plans)

    def ask(self, op_id: str, params: dict[str, Any], **options: Any) -> Any:
        facts = {"principal": "agent:one", "session": service_session("agent:one")}
        agent = make_verified_caller("example:write")(
            **{**facts, "effective_scopes": SCOPES, **self.asker}
        )
        return run(self.services, op_id=op_id, params=params, supplied=agent, **options)

    def planned(self, op_id: str, params: dict[str, Any]) -> str:
        preview = self.ask(op_id, params, require_plan=True)
        assert preview.code == "CONFIRMATION_REQUIRED", preview
        return str(preview.details["plan_ref"])

    def approve(self, plan_ref: str, role: str = "editors") -> None:
        who = person_context(self.leases, self.host, "person:ed", role)
        _decide(self.leases, who, plan_ref)

    def confirm(self, op_id: str, params: dict[str, Any], plan_ref: str) -> Any:
        return self.ask(op_id, params, require_plan=True, plan_ref=plan_ref)

    def status(self, plan_ref: str) -> str:
        return str(self.leases.rows[plan_ref]["status"])


def _shown(host: _Host, plan_ref: str) -> dict[str, Any]:
    item = host.leases.rows[approval_id_for(plan_ref)]
    return dict(json.loads(item["grant"]["arguments"]))


def test_a_covered_inner_call_runs_once_under_the_approval_that_named_it() -> None:
    """Also a tool that needs a plan on its own, and an action the engine does not trust."""
    rules = {"workflows.create": RULE, "fleet.call": RULE}
    host = _Host(rules, {"create": Effect.DESTRUCTIVE})
    host.trusted = False
    ref = host.planned("workflows.create", CREATE)
    shown = _shown(host, ref)
    assert (shown["calls.op"], shown["calls.server"], shown["calls.tool"]) == (
        "fleet.call",
        "business-process",
        "create",
    )
    waiting = host.confirm("workflows.create", CREATE, ref)
    assert waiting.code == "APPROVAL_REQUIRED" and host.connector.sent == []
    host.approve(ref)
    assert host.confirm("workflows.create", CREATE, ref).code == "OK"
    assert host.confirm("workflows.create", CREATE, ref).code == "OK"
    assert host.connector.sent == [("business-process", "create", CREATE)]
    assert host.connector.references == [approval_id_for(ref)]
    assert host.runtime.calls == ["workflows.create", "fleet.call"]


RETIRES = SCOPES | {"agent:component-write", "agent:library-write"}
RETIRE = {"roles.instances.retire": RULE, "agents.library.delete": RULE}


def _whole_session() -> Any:
    session = service_session("agent:one")
    vars(session).update(tenant="tenant:one", policy_version="p1", trace_context="t")
    return session


@pytest.fixture
def library(monkeypatch: pytest.MonkeyPatch) -> FakeLibrary:
    held = FakeLibrary()
    held.heads["r1"] = {"agent_id": "r1", "entry_revision": 4, "lifecycle": "published"}
    monkeypatch.setattr(agent_library, "engine_send", held.send)
    return held


@pytest.mark.spec("ARBORA-OPS-R912.1")
@pytest.mark.parametrize(
    ("op_id", "params"),
    [("roles.instances.retire", {"instance_id": "r1"})]
    + [("agents.library.delete", {"id": "r1"})],
)
def test_a_plan_to_retire_holds_the_revision_that_arbora_read(
    library: FakeLibrary, op_id: str, params: dict[str, Any]
) -> None:
    host = _Host(RETIRE)
    host.asker = {"effective_scopes": RETIRES, "session": _whole_session()}
    ref = host.planned(op_id, params)
    host.approve(ref)
    library.heads["r1"]["entry_revision"] = 5
    changed = host.confirm(op_id, params, ref)
    assert changed.code in {"PLAN_MISMATCH", "PLAN_STALE"}, changed
    assert library.heads["r1"]["lifecycle"] == "published"

    ref = host.planned(op_id, params)
    host.approve(ref)
    assert host.confirm(op_id, params, ref).code == "OK"
    retired = [op for _, op, _ in library.sent if op["operation"] == "retire"]
    assert [op["request"]["context"]["expected_revision"] for op in retired] == [5]


@pytest.mark.spec("ARBORA-OPS-R912.1")
def test_the_person_reads_the_revision_and_an_unknown_agent_has_no_plan(
    library: FakeLibrary,
) -> None:
    host = _Host(RETIRE)
    host.asker = {"effective_scopes": RETIRES, "session": _whole_session()}
    ref = host.planned("agents.library.delete", {"id": "r1"})
    assert _shown(host, ref)["expected_revision"] in {4, "4"}
    for op_id, name in (
        ("agents.library.delete", "id"),
        ("roles.instances.retire", "instance_id"),
    ):
        refused = host.ask(op_id, {name: "nobody"}, require_plan=True)
        assert refused.code == "NOT_FOUND"


CALL = {"server": "business-process", "tool": "create", "arguments": CREATE}


@pytest.mark.spec("ARBORA-OPS-R918.54")
@pytest.mark.parametrize(
    ("op_id", "params"), [("workflows.create", CREATE), ("fleet.call", CALL)]
)
def test_a_tool_with_another_definition_makes_the_plan_stale(
    op_id: str, params: dict[str, Any]
) -> None:
    host = _Host({op_id: RULE, TOOL: RULE}, {"create": Effect.DESTRUCTIVE})
    ref = host.planned(op_id, params)
    host.approve(ref)
    host.definition = "second"
    refused = host.confirm(op_id, params, ref)
    assert refused.code == "PLAN_STALE" and host.connector.sent == []
    assert "another definition" in refused.details["reason"]
    # A new plan asks a person about the tool as it is now.
    again = host.planned(op_id, params)
    host.approve(again)
    assert host.confirm(op_id, params, again).code == "OK"


@pytest.mark.spec("ARBORA-OPS-R918.54")
@pytest.mark.parametrize(
    ("op_id", "params"), [("workflows.create", CREATE), ("fleet.call", CALL)]
)
def test_an_approval_ends_with_the_release_that_it_was_given_for(
    op_id: str, params: dict[str, Any]
) -> None:
    host = _Host({op_id: RULE, TOOL: RULE}, {"create": Effect.DESTRUCTIVE})
    host.definition = bound_tool("first", "release a")
    ref = host.planned(op_id, params)
    host.approve(ref)
    for release, says in (("", "being read"), ("release b", "another release")):
        host.definition = bound_tool("first", release)
        refused = host.confirm(op_id, params, ref)
        assert refused.code == "PLAN_STALE" and host.connector.sent == []
        assert says in refused.details["reason"]
    # A connector that was only being read costs the approval nothing.
    host.definition = bound_tool("first", "release a")
    assert host.confirm(op_id, params, ref).code == "OK"


@pytest.mark.spec("ARBORA-OPS-R918.54")
@pytest.mark.parametrize(
    ("op_id", "params"), [("workflows.create", CREATE), ("fleet.call", CALL)]
)
def test_a_person_is_asked_again_about_the_next_release(
    op_id: str, params: dict[str, Any]
) -> None:
    host = _Host({op_id: RULE, TOOL: RULE}, {"create": Effect.DESTRUCTIVE})
    host.definition = bound_tool("first", "release a")
    host.approve(host.planned(op_id, params))
    host.definition = bound_tool("first", "release b")
    again = host.planned(op_id, params)
    assert host.confirm(op_id, params, again).code == "APPROVAL_REQUIRED"
    host.approve(again)
    assert host.confirm(op_id, params, again).code == "OK"


def test_the_rule_of_the_called_tool_gates_the_outer_plan_too() -> None:
    host = _Host({TOOL: RULE}, {"create": Effect.DESTRUCTIVE})
    ref = host.planned("workflows.create", CREATE)
    refused = host.confirm("workflows.create", CREATE, ref)
    assert refused.code == "APPROVAL_REQUIRED" and host.status(ref) == "active"
    host.approve(ref)
    assert host.confirm("workflows.create", CREATE, ref).code == "OK"


@pytest.mark.parametrize("outer", [{}, {"workflows.create": {"gate": "none"}}])
def test_a_destructive_inner_call_without_any_rule_never_runs(
    outer: dict[str, Any],
) -> None:
    host = _Host(outer, {"create": Effect.DESTRUCTIVE})
    ref = host.planned("workflows.create", CREATE)
    refused = host.confirm("workflows.create", CREATE, ref)
    assert refused.code == "APPROVAL_REQUIRED"
    assert refused.details["reason"] == "no approval rule covers this operation"
    assert host.status(ref) == "active" and host.connector.sent == []


@pytest.mark.parametrize(
    ("name", "value"),
    [("server", "elsewhere"), ("tool", "delete"), ("arguments", {"definition": {}})],
)
def test_another_server_tool_or_argument_is_not_covered(
    monkeypatch: pytest.MonkeyPatch, name: str, value: Any
) -> None:
    rules = {"workflows.create": RULE, "fleet.call": RULE}
    host = _Host(rules, {"create": Effect.DESTRUCTIVE})
    host.effects["delete"] = Effect.DESTRUCTIVE
    ref = host.planned("workflows.create", CREATE)
    host.approve(ref)
    asked = operator_surface.workflow_call

    # The handler asks for something else than the plan was made for.
    def other(op_id: str, params: Any) -> dict[str, Any]:
        call = asked(op_id, params)
        return (
            {**call, name: value} if "workflows.create" in host.runtime.calls else call
        )

    monkeypatch.setattr(operator_surface, "workflow_call", other)
    refused = host.confirm("workflows.create", CREATE, ref)
    assert refused.code == "CONFIRMATION_REQUIRED" and host.connector.sent == []


def test_a_changed_inner_call_makes_the_plan_another_plan(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    host = _Host({"workflows.create": RULE})
    ref = host.planned("workflows.create", CREATE)
    host.approve(ref)
    monkeypatch.setattr(operator_surface, "WORKFLOW_SERVER", "elsewhere")
    refused = host.confirm("workflows.create", CREATE, ref)
    assert refused.code == "PLAN_MISMATCH"
    assert host.status(ref) == "active" and host.connector.sent == []


def test_a_freely_chosen_inner_call_is_never_covered_and_costs_no_approval() -> None:
    command = {
        "command": "fleet.call",
        "args": {"server": "wiki", "tool": "delete", "arguments": {}},
    }
    host = _Host({"commands.execute": RULE})
    ref = host.planned("commands.execute", command)
    host.approve(ref)
    host.effects["delete"] = Effect.DESTRUCTIVE
    refused = host.confirm("commands.execute", command, ref)
    assert refused.code == "CONFIRMATION_REQUIRED"
    assert refused.details["inner_op"] == "fleet.call"
    assert host.status(ref) == "active" and host.connector.sent == []


def test_a_refusal_before_the_call_leaves_keeps_the_approval_usable() -> None:
    host = _Host({"workflows.create": RULE})
    ref = host.planned("workflows.create", CREATE)
    host.approve(ref)
    ready = host.services

    async def starting(_op: Any, _params: Any, _caller: Any) -> Any:
        raise TimeoutError

    host.services = replace(ready, fleet_effect=starting)
    refused = host.confirm("workflows.create", CREATE, ref)
    assert refused.code == "UNAVAILABLE" and refused.details["inner_op"] == "fleet.call"
    assert host.status(ref) == "active" and host.connector.sent == []
    host.services = ready
    assert host.confirm("workflows.create", CREATE, ref).code == "OK"


def test_a_lost_answer_uses_the_approval_up_and_is_never_repeated() -> None:
    host = _Host({"workflows.create": RULE})
    ref = host.planned("workflows.create", CREATE)
    host.approve(ref)
    host.connector.failure = ConnectionError("the answer is lost")
    assert host.confirm("workflows.create", CREATE, ref).code == "INDETERMINATE"
    assert host.status(ref) == "consumed" and len(host.connector.sent) == 1
    host.connector.failure = None
    assert host.confirm("workflows.create", CREATE, ref).code == "INDETERMINATE"
    assert len(host.connector.sent) == 1


@pytest.mark.parametrize("key", ["plan:one", "nested:one", nested_key("a", "b", None)])
def test_no_caller_can_send_the_key_of_an_inner_call(key: str) -> None:
    host = _Host({"workflows.create": RULE})
    refused = host.ask("workflows.create", CREATE, idempotency_key=key)
    assert refused.code == "INVALID_ARGUMENT"
    assert refused.details == {"field": "idempotency_key"} | refused.details


def test_two_rules_gate_the_plan_together() -> None:
    """Whoever approves satisfies the rule of the operation and the rule of the tool."""
    strict = {**RULE, "approver_roles": ["owners", "editors"], "two_person": True}
    host = _Host({"workflows.create": RULE, TOOL: strict})
    ref = host.planned("workflows.create", CREATE)
    grant = host.leases.rows[approval_id_for(ref)]["grant"]
    assert (grant["approver_roles"], grant["gate_two_person"]) == (["editors"], True)
    nobody = _Host({"workflows.create": RULE, TOOL: {**RULE, "approver_roles": ["x"]}})
    refused = nobody.ask("workflows.create", CREATE, require_plan=True)
    assert refused.code == "POLICY_DENIED"
    assert refused.details["reason"] == "no role satisfies both approval rules"
    assert nobody.leases.rows == {} and nobody.connector.sent == []


NONE = {"gate": "none"}


@pytest.mark.parametrize(
    ("outer", "called", "outer_rule", "inner_rule", "gated"),
    [
        # The rule of the operation stands for an inner write.
        ("workflows.create", "write", RULE, None, True),
        # For a destructive or administrative call the tool needs a rule of its own.
        ("workflows.create", "destructive", RULE, None, False),
        ("workflows.create", "admin", RULE, None, False),
        ("workflows.create", "destructive", RULE, RULE, True),
        ("workflows.create", "destructive", None, RULE, True),
        # The operation is as grave itself, or moves money.
        ("grave.op", "destructive", RULE, None, True),
        ("orders.change", "destructive", RULE, None, True),
        # The rule of the tool never stands for a grave operation or for money.
        ("grave.op", "write", None, RULE, False),
        ("orders.change", "destructive", None, RULE, False),
        # "No approval" for the operation never frees the inner call.
        ("grave.op", "destructive", NONE, None, False),
        ("workflows.create", "write", NONE, None, False),
    ],
)
def test_which_rule_stands_for_the_inner_call(
    outer: str, called: str, outer_rule: Any, inner_rule: Any, gated: bool
) -> None:
    effect = Effect.DESTRUCTIVE if outer == "grave.op" else Effect.WRITE
    op = SimpleNamespace(id=outer, effect=effect, built_in_rule=False)
    inner = InnerPlan("fleet.call", TOOL, called, "digest")
    rules = {outer: outer_rule, TOOL: inner_rule}

    async def read(name: str, _tenant: str) -> Any:
        return rules.get(name)

    key = gate_key(op, outer, inner.as_text())
    gate = asyncio.run(current_gate(read, key, "t1"))
    assert gate.source == ("engine" if gated else "default")


@pytest.mark.parametrize(
    "tool", ["wipe with backup", "status with wipe", 'x", "y', '["status", "wipe"]']
)
def test_a_tool_name_is_never_read_as_two_classes(tool: str) -> None:
    """The rule of exactly this tool is asked for, alone and as an inner call."""
    asked: list[str] = []

    async def read(name: str, _tenant: str) -> Any:
        asked.append(name)
        return RULE

    judged = action_class("fleet.call", {"server": "srv", "tool": tool})
    asyncio.run(current_gate(read, judged, "t1"))
    assert asked == [judged]
    op = SimpleNamespace(
        id="workflows.create", effect=Effect.WRITE, built_in_rule=False
    )
    inner = InnerPlan("fleet.call", judged, "write", "digest")
    key = gate_key(op, op.id, inner.as_text())
    asyncio.run(current_gate(read, key, "t1"))
    assert asked == [judged, op.id, judged]
    assert RuleSetParams(action_kind=judged, required_role="r").action_kind == judged
    with pytest.raises(ValueError, match="action_kind"):
        RuleSetParams(action_kind=key, required_role="r")


def test_the_paper_order_keeps_the_venue_its_approver_read() -> None:
    from tests.finance import _venue_declared as venue

    held = venue.declarations()
    port = venue.account_context("acct-1").services["finance_read_port"]
    bound: dict[str, Any] = {"fleet_declarations": held, "tool_declarations": held}
    host = _Host({"orders.paper_submit": RULE}, **bound, finance_read_port=port)
    order = {"account_id": "acct-1", "symbol": "AAPL", "side": "buy", "qty": 2.0}
    ref = host.planned("orders.paper_submit", order)
    shown = _shown(host, ref)
    assert shown["calls.tool"] == "emerald_orders_submit" and shown["symbol"] == "AAPL"
    host.approve(ref)
    done = host.confirm("orders.paper_submit", order, ref)
    assert done.code == "OK", done
    ((_server, tool, sent),) = host.connector.sent
    assert (tool, sent["mode"], sent["symbol"]) == (
        "emerald_orders_submit",
        "paper",
        "AAPL",
    )


def test_every_listed_operation_exists_and_every_nesting_module_is_known() -> None:
    """A handler that starts to call another operation is a decision made here."""
    from pathlib import Path

    assert set(INNER_CALLS) <= {op.id for op in get_registry()}
    root = Path(fleet.__file__).parents[2]
    nesting = {
        str(path.relative_to(root))
        for path in root.rglob("*.py")
        if "nested_invoke import" in path.read_text(encoding="utf-8")
    }
    assert nesting == {
        "api/domain/finance/fleet_read_port.py",
        "api/domain/fleet/fleet_tool_call.py",
        "api/ops/_common.py",
        "api/ops/atlas.py",
        "api/ops/composed_execution.py",
        "api/ops/development_effects.py",
        "api/ops/ecosystem.py",
        "api/ops/finance.py",
        "api/ops/incident_source.py",
        "api/ops/inner_calls.py",
        "api/ops/market_compute.py",
        "api/ops/market_detail.py",
        "api/ops/ontology_objects.py",
        "api/ops/operator_surface.py",
        "api/ops/write_back.py",
        "fleet/scaling/fleet_actuator.py",
    }
    assert callable(finance.paper_order_call)
