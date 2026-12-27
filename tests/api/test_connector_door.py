"""One way from an operation to a connector: the check of ``fleet.call`` (ARBORA-OPS-R918.30)."""

from __future__ import annotations

import ast
import inspect
from collections.abc import Awaitable, Callable
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

import arbora
from arbora.api.domain.fleet.fleet_tool_call import call_capability, call_fleet_tool
from arbora.api.errors import FleetRefusal
from arbora.api.invoke.audit import EffectReservation, ReservationState
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops._common import FleetCaller
from arbora.api.ops.nested_invoke import ConnectorCallFailed, call_connector
from arbora.api.registry import Confirm, Effect
from arbora.fleet_tool_call import call_fleet_tool as direct_call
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
    return await FleetCaller(context).call(server, tool, args, read_only=False)


WAYS: tuple[Call, ...] = (
    partial(call_connector, read_only=False),
    partial(call_fleet_tool, read_only=False),
    _by_the_caller,
)


class _Journal:
    """An effect journal that replays what it completed."""

    def __init__(self) -> None:
        self.done: dict[str, Any] = {}

    async def reserve(
        self, key: str, _binding: str, _asked: str = ""
    ) -> EffectReservation:
        if key in self.done:
            return EffectReservation(
                key, ReservationState("completed"), outcome=self.done[key]
            )
        return EffectReservation(key, ReservationState("acquired"))

    async def lose(self, reference: str) -> None:
        """The entry stays open."""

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
        await call_connector(context, "wiki", "edit", {"page": "one"}, read_only=False)
        read = await call_connector(
            context, "wiki", "read", {"page": "one"}, read_only=False
        )
        assert read == {"text": "hello"}
    await call_connector(context, "wiki", "edit", {"page": "two"}, read_only=False)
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
        await call_connector(context, "wiki", "lost", {}, read_only=False)
    with pytest.raises(FleetRefusal) as refused:
        await call_connector(context, "wiki", "denied", {}, read_only=False)
    assert refused.value.code == "RATE_LIMITED"


async def test_without_the_composed_operations_nothing_is_called() -> None:
    gateway = FakeGateway({("wiki", "edit"): FakeTool(effect=Effect.WRITE)})
    bare = SimpleNamespace(
        services={"fleet_gateway": gateway}, caller=execution_caller()
    )
    with pytest.raises(OperationRefused) as refused:
        await call_connector(bare, "wiki", "edit", {}, read_only=False)
    assert refused.value.code == "UNAVAILABLE" and gateway.calls == []


#: The functions where a request leaves for a tool, and why each of them may send one.
SENDERS = {
    "api/ops/fleet.py::_forward": "fleet.call itself: the whole check is before it",
    "fleet/connector_read.py::read_connector": "a job; the gateway refuses all but a read",
    "api/ops/development_effects.py::_sent": "unpacked for FleetCaller.call, so fleet.call checks it",
    "mcp_server/fleet_composition.py::LateFleetGateway.call": "the gateway itself, bound late",
    "fleet/child_send.py::send_to_child": "the last line, asks the switches; its users are listed",
    "fleet/child_mounts.py::ChildMounts.__init__": "the transport under the gateway",
    "fleet/child_mounts.py::ChildMounts._call_shared": "the transport under the gateway",
    "fleet/child_resilience.py::ChildRuntime._send_tool.invoke": "the transport under the gateway",
    "fleet/multiplexer.py::MCPMultiplexer.__init__": "the transport under the gateway",
    "fleet/multiplexer.py::MCPMultiplexer.call_proxied_tool": "the transport under the gateway",
    "fleet/multiplexer.py::MCPMultiplexer.delegate_server_tool": "the transport under the gateway",
    "fleet/proxied_calls.py::ProxiedCalls._send_proxied_call": "the transport under the gateway",
    "fleet/proxied_calls.py::ProxiedCalls._invoke_oauth_tool.send": "the transport under the gateway",
    "fleet/gateway_ops.py::FleetGateway.prompts_get": "asks the engine, then at each read",
    "fleet/gateway_ops.py::FleetGateway.resources_read": "asks the engine, then at each read",
    "fleet/child_mounts.py::ChildMounts.get_server_prompt": "the transport under the gateway",
    "fleet/child_mounts.py::ChildMounts.read_server_resource": "the transport under the gateway",
    "fleet/multiplexer.py::MCPMultiplexer.get_server_prompt": "the transport under the gateway",
    "fleet/multiplexer.py::MCPMultiplexer.read_server_resource": "the transport under the gateway",
    "fleet/child_resilience.py::ChildRuntime._send_request.asked_and_sent": "asks before each send",
    "fleet/task_forwarding.py::TaskForwarding._send_task_request": "asks before each send",
    "fleet/proxied_calls.py::ProxiedCalls._preflight_openapi_schema": "the schema of an admitted call",
    "fleet/onboarding_capture.py::_PacedSession._read": "arbora reads the pack for its import",
    "fleet/handed_packs.py::_file": "arbora reads the finished pack for its import",
    "fleet/onboarding_service.py::served_catalog_digest": "arbora compares the pack at a handshake",
    "fleet/release_gate.py::ReleaseGate._served": "arbora reads the release evidence",
    "fleet/release_gate.py::_ReleaseView.read_resource": "arbora reads the release evidence",
    "fleet/withheld_tools.py::note_withheld_tools": "arbora reads which tools are left out",
    "fleet/release_proof.py::_evidence_or_fault": "arbora reads the release evidence",
    "fleet/client_toolsets.py::_HostToolClient.read_resource": "a port of the harness that no operation uses",
    "mcp_server/backing/eunomia_principal.py::JwtPrincipalEunomiaMiddleware.on_get_prompt": "the prompt list of the own process",
    "fleet_tool_call.py::_gated_call": "reads only, see the one caller in mining_tools",
    "mcp_server/backing/tools/mining_tools.py::_deep_call_delegate": "asks for reads only",
    "deployment/doctor_observability.py::_call_langfuse_child.call": "two fixed reads of the operator",
    "fleet/client_toolsets.py::_HostToolClient.call_tool": "a port of the harness that no operation uses",
    "mcp_server/webui_mcp_delegation.py::_call_native_tool": "arbora's own door, as the person",
    "evals/adapters.py::McpDoor.call": "arbora's own door in a sandbox",
    "deployment/acceptance/runner.py::Arbora.verb": "arbora's own door, as a caller",
    "deployment/sandbox.py::_fixture_mode_of": "asks a sandbox fixture for its role",
    "mcp_server/backing/connector_surface.py::run_operation": "tools of the own process",
    "mcp_server/backing/tools/intent_tools.py::_host_operation._run": "tools of the own process",
}

#: What hands a call to a tool. ``call_fleet_tool`` counts when it is the one of
#: ``arbora.fleet_tool_call``, which opens an own connection beside the gateway, and
#: ``send_to_child`` wherever it comes from ``arbora.fleet.child_send``.
_TRANSPORT = frozenset(
    {
        "delegate_server_tool",
        "call_proxied_tool",
        "call_tool",
        "send_request",
        "read_resource",
        "get_prompt",
        "get_server_prompt",
        "read_server_resource",
        "call_request",
    }
)
_DIRECT = "arbora.fleet_tool_call"
_SENDING = {_DIRECT: "call_fleet_tool", "arbora.fleet.child_send": "send_to_child"}


def _direct_names(tree: ast.Module) -> set[str]:
    """The names of this file that mean the function with the own connection."""
    return {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.name == _SENDING.get(str(node.module))
    }


def _sends(node: ast.AST, direct: set[str]) -> bool:
    """A use of the transport, also one that is handed on, named in a text or unpacked."""
    if isinstance(node, ast.Attribute):
        return node.attr in _TRANSPORT
    if isinstance(node, ast.Constant):
        return node.value in (*_TRANSPORT, "expected_effect")
    if isinstance(node, ast.Name):
        return node.id in direct and isinstance(node.ctx, ast.Load)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        named = {keyword.arg for keyword in node.keywords}
        # An unpacked mapping (``None``) can hold ``expected_effect`` unseen.
        return node.func.attr == "call" and bool(named & {"expected_effect", None})
    return False


def _senders(node: ast.AST, direct: set[str], owner: str = "") -> set[str]:
    """The outermost functions, or the methods, in which something is sent."""
    found = {owner} if _sends(node, direct) else set()
    for child in ast.iter_child_nodes(node):
        inner = owner
        if isinstance(child, ast.ClassDef):
            inner = f"{owner}.{child.name}".lstrip(".")
        elif isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
            inner = f"{owner}.{child.name}".lstrip(".")
        found |= _senders(child, direct, inner)
    return found


def _found_in(text: str) -> set[str]:
    tree = ast.parse(text)
    return _senders(tree, _direct_names(tree))


@pytest.mark.parametrize(
    "line",
    [
        "gateway.call(who, server, tool, {}, expected_effect=effect)",
        "gateway.call(who, server, tool, {}, **options)",
        "options = {'expected_effect': effect}",
        "mux.delegate_server_tool(server, tool)",
        "partial(mux.delegate_server_tool, server)",
        "mux.call_proxied_tool(tool, {})",
        "client.call_tool(tool, {})",
        "getattr(client, 'call_tool')(tool, {})",
        "call_fleet_tool(tool=tool, server=server, read_only=True)",
        "other(tool=tool, server=server, read_only=True)",
        "send_to_child(client, tool, {}, serves)",
        "partial(sending, client, tool)",
    ],
)
def test_every_form_of_a_request_is_seen(line: str) -> None:
    names = "call_fleet_tool, call_fleet_tool as other"
    sender = (
        "from arbora.fleet.child_send import send_to_child, send_to_child as sending"
    )
    text = f"from {_DIRECT} import {names}\n{sender}\n"
    text += f"class A:\n  def b(self):\n    {line}\n"
    assert _found_in(text) == {"A.b"}


def test_no_other_function_sends_a_request_to_a_connector() -> None:
    root = Path(arbora.__file__).parent
    found = {
        f"{path.relative_to(root)}::{owner}"
        for path in root.rglob("*.py")
        for owner in _found_in(path.read_text(encoding="utf-8"))
    }
    assert found == set(SENDERS)


def test_every_place_says_whether_it_only_reads() -> None:
    """The way to a connector has no default that would let a change through."""
    ways = (call_connector, call_fleet_tool, FleetCaller.call, direct_call)
    capabilities = (call_capability, FleetCaller.call_capability)
    for way in (*ways, *capabilities):
        flag = inspect.signature(way).parameters["read_only"]
        assert flag.default is flag.empty and flag.kind is flag.KEYWORD_ONLY, way


def test_only_reads_use_the_own_connection() -> None:
    path = Path(arbora.__file__).parent / "mcp_server/backing/tools/mining_tools.py"
    calls = [
        node
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "call_fleet_tool"
    ]
    flags = [
        ast.literal_eval(keyword.value)
        for call in calls
        for keyword in call.keywords
        if keyword.arg == "read_only"
    ]
    assert flags == [True] * len(calls) and calls
