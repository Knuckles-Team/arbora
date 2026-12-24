"""One way from an operation to a connector: the check of ``fleet.call`` (ARBORA-OPS-R918.30)."""

from __future__ import annotations

import ast
from collections.abc import Awaitable, Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import arbora
from arbora.api.domain.fleet.fleet_tool_call import call_fleet_tool
from arbora.api.errors import FleetRefusal
from arbora.api.invoke.audit import EffectReservation, ReservationState
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import FleetCaller
from arbora.api.ops.nested_invoke import ConnectorCallFailed, call_connector
from arbora.api.registry import Confirm, Effect
from tests._execution_support import (
    FakeAuditServices,
    FakeGateway,
    FakeTool,
    execution_caller,
    execution_context,
)

pytestmark = pytest.mark.spec("ARBORA-OPS-R918.30")

Call = Callable[[Any, str, str, dict[str, Any]], Awaitable[Any]]


async def _by_the_caller(context: Any, server: str, tool: str, args: Any) -> Any:
    return await FleetCaller(context).call(server, tool, args)


WAYS: tuple[Call, ...] = (call_connector, call_fleet_tool, _by_the_caller)


class _Journal:
    """An effect journal that replays what it completed."""

    def __init__(self) -> None:
        self.done: dict[str, Any] = {}

    async def reserve(self, key: str, _binding: str) -> EffectReservation:
        if key in self.done:
            return EffectReservation(
                key, ReservationState("completed"), outcome=self.done[key]
            )
        return EffectReservation(key, ReservationState("acquired"))

    async def complete(self, reference: str, outcome: Any) -> None:
        self.done[reference] = outcome


def _context(gateway: FakeGateway, **options: Any) -> Any:
    context = execution_context(gateway=gateway, **options)
    object.__setattr__(context.operation_services, "effects", _Journal())
    return context


@pytest.mark.parametrize("way", WAYS)
@pytest.mark.parametrize(
    "tool",
    [
        FakeTool(effect=Effect.DESTRUCTIVE),
        # An external tool that reads, but only while a person watches.
        FakeTool(effect=Effect.READ, confirm=Confirm.PLAN),
        FakeTool(effect=Effect.WRITE, confirm=Confirm.PLAN),
    ],
)
async def test_a_tool_that_asks_a_person_is_refused_inside_an_operation(
    way: Call, tool: FakeTool
) -> None:
    gateway = FakeGateway({("wiki", "delete"): tool})
    with pytest.raises(OperationRefused) as refused:
        await way(_context(gateway), "wiki", "delete", {"page": "one"})
    assert refused.value.code == "CONFIRMATION_REQUIRED" and gateway.calls == []


@pytest.mark.parametrize("way", WAYS)
async def test_the_rights_and_the_audit_record_are_those_of_a_direct_call(
    way: Call,
) -> None:
    gateway = FakeGateway({("wiki", "edit"): FakeTool(effect=Effect.WRITE)})
    audit = FakeAuditServices()
    context = _context(gateway, audit_services=audit)
    assert await way(context, "wiki", "edit", {"page": "one"}) == {"value": 1}
    assert [event["op"] for event in audit.events] == ["fleet.call"]
    bare = _context(gateway, caller=execution_caller(scopes=frozenset({"kg:write"})))
    with pytest.raises(OperationRefused) as refused:
        await way(bare, "wiki", "edit", {"page": "two"})
    assert refused.value.code == "SCOPE_REQUIRED" and len(gateway.calls) == 1


async def test_a_repeated_write_is_one_write_and_a_repeated_read_reads_again() -> None:
    tools = {
        ("wiki", "edit"): FakeTool(effect=Effect.WRITE),
        ("wiki", "read"): FakeTool(effect=Effect.READ, result={"text": "hello"}),
    }
    gateway = FakeGateway(tools)
    context = _context(gateway)
    for _ in range(2):
        await call_connector(context, "wiki", "edit", {"page": "one"})
        read = await call_connector(context, "wiki", "read", {"page": "one"})
        assert read == {"text": "hello"}
    await call_connector(context, "wiki", "edit", {"page": "two"})
    asked = [(tool, args["page"]) for _, tool, args, _ in gateway.calls]
    assert asked == [("edit", "one"), ("read", "one"), ("read", "one"), ("edit", "two")]


async def test_a_reading_place_refuses_every_other_tool_before_it_is_sent() -> None:
    gateway = FakeGateway({("wiki", "edit"): FakeTool(effect=Effect.WRITE)})
    with pytest.raises(OperationRefused) as refused:
        await call_connector(_context(gateway), "wiki", "edit", {}, read_only=True)
    assert refused.value.code == "CONFIRMATION_REQUIRED" and gateway.calls == []


@pytest.mark.parametrize("effect", [Effect.READ, Effect.WRITE])
async def test_an_unknown_end_and_a_refusal_of_the_connector_stay_apart(
    effect: Effect,
) -> None:
    lost = FakeTool(effect=effect, call_error=RuntimeError("connection lost"))
    denied = FakeTool(effect=effect, call_error=FleetRefusal("RATE_LIMITED", "w", "t"))
    gateway = FakeGateway({("wiki", "lost"): lost, ("wiki", "denied"): denied})
    context = _context(gateway)
    with pytest.raises(ConnectorCallFailed):
        await call_connector(context, "wiki", "lost", {})
    with pytest.raises(FleetRefusal) as refused:
        await call_connector(context, "wiki", "denied", {})
    assert refused.value.code == "RATE_LIMITED"


async def test_without_the_composed_operations_nothing_is_called() -> None:
    gateway = FakeGateway({("wiki", "edit"): FakeTool(effect=Effect.WRITE)})
    bare = SimpleNamespace(
        services={"fleet_gateway": gateway}, caller=execution_caller()
    )
    with pytest.raises(OperationRefused) as refused:
        await call_connector(bare, "wiki", "edit", {})
    assert refused.value.code == "UNAVAILABLE" and gateway.calls == []


#: Where a request leaves for a connector, and why that place may send one.
SENDERS = {
    "api/ops/fleet.py": "fleet.call itself: the whole check is behind it",
    "fleet/connector_read.py": "reads of a job; the gateway refuses every other tool",
    "fleet/multiplexer.py": "the transport under the gateway and the doctor",
    "deployment/doctor_observability.py": "two fixed reads of the operator's own check",
}


def _calls_a_connector(node: ast.Call) -> bool:
    """A ``.call(…, expected_effect=…)`` of the gateway, or the transport under it."""
    if not isinstance(node.func, ast.Attribute):
        return False
    named = {keyword.arg for keyword in node.keywords}
    return node.func.attr == "delegate_server_tool" or (
        node.func.attr == "call" and "expected_effect" in named
    )


def _takes_the_transport(node: ast.AST) -> bool:
    """The transport handed on without a call, as ``partial`` does."""
    return isinstance(node, ast.Attribute) and node.attr == "delegate_server_tool"


def test_no_other_place_sends_a_request_to_a_connector() -> None:
    """``expected_effect`` is required by the gateway, so no call of it can hide."""
    root = Path(arbora.__file__).parent
    found = set()
    for path in root.rglob("*.py"):
        nodes = list(ast.walk(ast.parse(path.read_text(encoding="utf-8"))))
        if any(
            _takes_the_transport(node)
            or (isinstance(node, ast.Call) and _calls_a_connector(node))
            for node in nodes
        ):
            found.add(str(path.relative_to(root)))
    assert found == set(SENDERS)
