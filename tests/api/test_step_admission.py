"""A recoverable step runs without a per-run receipt only inside an approved playbook (ARBORA-OPS-R070.2).

The engine is a stateful node double and the playbook approval and tool declarations are
fakes at the service boundary; no host, cluster or provider is called.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import step_admission as door
from arbora.api.ops.registry_factory import get_registry
from tests.api._lane_double import EngineDouble, context
from tests.api.test_generic_approval_receipt import Graph

APPROVAL: dict[str, Any] = {
    "tenant_id": "t1",
    "tested": True,
    "human_approved": True,
    "auto_runnable": True,
    "health_check": True,
    "stop_on_failure": True,
    "operations": ["hosts/restart_service"],
    "scope": ["web-1"],
    "run_limit": 2,
}
STEP = {
    "playbook_id": "pb1",
    "run_id": "r1",
    "server": "hosts",
    "tool": "restart_service",
    "target": "web-1",
}


class Declarations:
    def __init__(self, classes: dict[str, str]) -> None:
        self.classes = classes

    async def effect_class(self, _context: Any, server: str, tool: str) -> str | None:
        return self.classes.get(f"{server}/{tool}")


def _approvals(value: Any) -> Any:
    port = SimpleNamespace(approval_value=value)

    async def approval(_context: Any, _playbook: str) -> Any:
        return port.approval_value

    port.approval = approval
    return port


def stack(
    monkeypatch: pytest.MonkeyPatch,
    classes: dict[str, str] | None = None,
    approval: Any = APPROVAL,
    bound: bool = True,
) -> tuple[Graph, Any]:
    graph = Graph()
    client = EngineDouble(
        CreateNodeIfAbsent=graph.create,
        GetNodePropertiesBatch=graph.read,
        CompareAndSetNodeFields=graph.cas,
    )
    ctx = context(client, monkeypatch, tenant="t1")
    ctx.caller = SimpleNamespace(
        tenant="t1", principal="service:runner", engine_claims={"principal": "x"}
    )
    ctx.services["tool_declarations"] = Declarations(
        {"hosts/restart_service": door.RECOVERABLE, **(classes or {})}
    )
    if bound:
        ctx.services["playbook_approvals"] = _approvals(approval)
    return graph, ctx


async def admit(ctx: Any, **override: Any) -> dict[str, Any]:
    return (await door.handle_step_admit(ctx, {**STEP, **override}, None))["value"]  # type: ignore[arg-type]


async def refusal(coro: Any) -> tuple[str, Any]:
    with pytest.raises(OperationRefused) as refused:
        await coro
    return refused.value.code, refused.value.details.get("reason")


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R070.2")
async def test_a_restart_inside_an_approved_playbook_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _graph, ctx = stack(monkeypatch)
    first = await admit(ctx)
    assert first == {"admitted": True, "run_number": 1, "health_check": True}
    assert (await admit(ctx))["run_number"] == 2


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R070.2")
async def test_the_same_restart_outside_a_playbook_stops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph, ctx = stack(monkeypatch, approval=None)
    assert await refusal(admit(ctx)) == ("APPROVAL_REQUIRED", "no_playbook_approval")
    # No approval authority bound at all: the step stops, nothing is assumed approved.
    graph, ctx = stack(monkeypatch, bound=False)
    assert (await refusal(admit(ctx)))[0] == "UNAVAILABLE"
    # An approval that is not tested, human approved and auto-runnable lifts nothing.
    for flag in (
        "tested",
        "human_approved",
        "auto_runnable",
        "health_check",
        "stop_on_failure",
    ):
        _g, ctx = stack(monkeypatch, approval={**APPROVAL, flag: False})
        assert await refusal(admit(ctx)) == (
            "APPROVAL_REQUIRED",
            "playbook_not_auto_runnable",
        )
    _g, ctx = stack(monkeypatch, approval={**APPROVAL, "tenant_id": "t2"})
    assert (await refusal(admit(ctx)))[1] == "no_playbook_approval"
    assert graph.nodes == {}


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R070.2")
async def test_a_target_or_operation_outside_the_approval_stops(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _graph, ctx = stack(monkeypatch, classes={"hosts/stop_service": door.RECOVERABLE})
    assert await refusal(admit(ctx, target="db-1")) == (
        "APPROVAL_REQUIRED",
        "target_outside_scope",
    )
    assert await refusal(admit(ctx, tool="stop_service")) == (
        "APPROVAL_REQUIRED",
        "operation_not_named",
    )


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R070.2")
async def test_the_run_limit_and_a_failed_health_check_stop_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _graph, ctx = stack(monkeypatch)
    await admit(ctx)
    await admit(ctx)
    assert (await refusal(admit(ctx)))[0] == "RESOURCE_LIMIT"
    # A failed health check stops the next step of a fresh run at its first failure.
    await admit(ctx, run_id="r2")
    failed = await door.handle_step_report(
        ctx,
        {"playbook_id": "pb1", "run_id": "r2", "healthy": False},
        None,  # type: ignore[arg-type]
    )
    assert failed["value"]["stopped"] is True
    assert await refusal(admit(ctx, run_id="r2")) == (
        "APPROVAL_REQUIRED",
        "run_stopped",
    )


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-OPS-R070.2")
async def test_irreversible_money_and_undeclared_tools_need_a_receipt_even_in_a_playbook(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    classes = {
        "hosts/delete_volume": "irreversible_loss",
        "hosts/pay_invoice": "moves_money",
    }
    approval = {**APPROVAL, "operations": [*APPROVAL["operations"], *classes]}
    _graph, ctx = stack(monkeypatch, classes, approval)
    for tool in ("delete_volume", "pay_invoice", "undeclared_tool"):
        approval["operations"].append(f"hosts/{tool}")
        code, reason = await refusal(admit(ctx, tool=tool))
        assert (code, reason) == ("APPROVAL_REQUIRED", "a per-run receipt is required")
    # No declaration service bound: every tool, even a restart, is undeclared.
    ctx.services.pop("tool_declarations")
    assert (await refusal(admit(ctx)))[1] == "a per-run receipt is required"


@pytest.mark.spec("ARBORA-OPS-R070.2")
def test_the_admission_operations_are_for_the_host_only() -> None:
    declared = {op.id: op for op in door.operations()}
    assert set(declared) == {"approvals.step.admit", "approvals.step.report"}
    for op in declared.values():
        assert op.principals.value == "service_only"
        assert get_registry().get(op.id) is None


@pytest.mark.spec("ARBORA-OPS-R070.2")
def test_the_tool_declarations_come_from_the_admitted_pack_annotations() -> None:
    from medulla.generated.connector_pack import PackAnnotations, PackEntryKind

    from arbora.fleet.declarations import Declarations, tool_effects

    def entry(name: str, **hints: Any) -> Any:
        return SimpleNamespace(
            kind=PackEntryKind.TOOL,
            name=name,
            annotations=PackAnnotations(**hints) if hints else None,
        )

    entries = [
        entry("hosts_list", read_only_hint=True),
        entry("hosts_remove", destructive_hint=True),
        entry("hosts_restart", destructive_hint=False, idempotent_hint=True),
        entry("hosts_odd", read_only_hint=True, destructive_hint=True),
        entry("hosts_bare"),
        SimpleNamespace(kind=PackEntryKind.SKILL, name="guide", annotations=None),
    ]
    effects = tool_effects(entries)
    assert (
        effects
        == {
            "hosts_list": "read_only",
            "hosts_remove": "irreversible",
            "hosts_restart": "irreversible",  # the pack has no way to declare a recoverable one
            "hosts_odd": "irreversible",
            "hosts_bare": "irreversible",
        }
    )
    declared = Declarations()
    declared.remember_tool_effects("hosts", effects)
    # An unadmitted pack declares nothing; once the engine admitted it, its tools do.
    assert declared.effect_class("hosts", "hosts_list") is None
    declared.remember_deployed("hosts", object())
    assert declared.effect_class("hosts", "hosts_list") == "read_only"
    assert declared.effect_class("hosts", "unknown") is None
    assert declared.effect_class("other", "hosts_list") is None
