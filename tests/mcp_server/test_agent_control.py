"""Typed AU control-plane composition tests."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api import contracts
from arbora.api.contracts.agent_control_plane import GraphRlmRunRequest
from arbora.api.ops.agents import handle_rlm
from arbora.api.ops.ports import PORTS_BINDING, OperationPorts
from arbora.api.ops.registry_factory import get_registry
from arbora.core.settings import RuntimeConfig
from arbora.mcp_server import runtime
from arbora.mcp_server.agent_control import register_graph_rlm
from arbora.mcp_server.host_caches import ToolTable
from arbora.security.actor_context import ActorContext, ActorType
from arbora.security.process_authority import ProcessAuthority
from arbora.security.run_rights import without_approvals
from arbora.security.session import GraphSession, resolve_session
from tests.security._signed_in import DECIDING, approver


class Mcp:
    """A fake structurally satisfying ``arbora.mcp_server.agent_control.ToolRegistrar``."""

    def __init__(self) -> None:
        self.tools: dict[str, Any] = {}

    def tool(self, **kwargs: Any) -> Callable[[Any], Any]:
        name = kwargs["name"]

        def decorate(function: Any) -> Any:
            self.tools[name] = function
            return function

        return decorate


async def test_the_program_of_a_run_decides_no_approval() -> None:
    """ARBORA-IDENTITY-R004.1: it works for the person and is not that person."""
    mcp, person, seen = Mcp(), approver(), []

    def factory(_client: Any, session: Any, **_ports: Any) -> Any:
        seen.append(session)
        raise PermissionError("the program would start here")

    table = ToolTable(ProcessAuthority(config=RuntimeConfig()))
    table.authority.bind_session(person)
    register_graph_rlm(
        mcp,
        table,
        client_for_session=lambda _session: object(),
        origins=object(),
        run_port=object(),  # type: ignore[arg-type]
        factory=factory,
    )
    request = GraphRlmRunRequest(task="inspect", input_text="state")
    with pytest.raises(PermissionError):
        await mcp.tools["graph_rlm"](request)
    assert seen == [without_approvals(person)] and not DECIDING & seen[0].scopes


async def test_the_served_program_decides_no_approval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[Any] = []

    def compose(_client: Any, session: Any, **_ports: Any) -> Any:
        seen.append(session)
        raise PermissionError("the program would start here")

    monkeypatch.setattr(contracts, "compose_agent_control_plane", compose)
    ports = replace(OperationPorts.unbound(), run_executors=lambda **_ports: object())
    services = {
        PORTS_BINDING: ports,
        "run_origins": object(),
        "config": RuntimeConfig(),
    }
    person = approver()
    context: Any = SimpleNamespace(
        caller=SimpleNamespace(session=person), client=object(), services=services
    )
    request = {"action": "run", "task": "inspect", "input_text": "state"}
    with pytest.raises(PermissionError):
        await handle_rlm(context, {"request": request}, get_registry().get("rlm.run"))
    assert seen == [without_approvals(person)]


def _verified_session() -> GraphSession:
    actor = ActorContext(
        actor_id="rlm-user",
        actor_type=ActorType.HUMAN,
        roles=("user",),
        tenant_id="tenant-a",
        authenticated=True,
    )
    return GraphSession(
        actor=actor,
        tenant="tenant-a",
        scopes=frozenset({"kg:read"}),
        graph="tenant-a",
        policy_version="policy-7",
        audience="graph-runtime",
    )


@pytest.mark.asyncio
async def test_graph_rlm_is_composed_from_injected_authorities() -> None:
    mcp = Mcp()
    client = object()
    session = _verified_session()
    calls: list[GraphRlmRunRequest] = []

    class ControlPlane:
        async def graph_rlm(self, request: GraphRlmRunRequest):
            calls.append(request)
            return SimpleNamespace(model_dump_json=lambda: '{"action":"run","ok":true}')

    def factory(
        actual_client: Any, actual_session: Any, *, origins: Any, run_port: Any
    ):
        assert actual_client is client
        assert actual_session is session
        assert resolve_session(actual_session) is session
        return ControlPlane()

    table = ToolTable(ProcessAuthority(config=RuntimeConfig()))
    table.authority.bind_session(session)
    register_graph_rlm(
        mcp,
        table,
        client_for_session=lambda actual_session: (
            client if actual_session is session else None
        ),
        origins=object(),
        run_port=object(),  # type: ignore[arg-type]
        factory=factory,
    )
    request = GraphRlmRunRequest(task="inspect", input_text="state")
    assert await mcp.tools["graph_rlm"](request) == ('{"action":"run","ok":true}')
    assert calls == [request]
    # ARBORA-FLEET-R029.2: the operation is a backing-server tool reached
    # through ``act``; it never enters the tool table or its routes, so the
    # ToolSpec universe and the candidate builder's coverage gates stay exact.
    assert "graph_rlm" not in table
    assert "graph_rlm" not in table.routes


@pytest.mark.asyncio
async def test_graph_rlm_call_has_no_unverified_fallback() -> None:
    mcp = Mcp()

    @contextlib.contextmanager
    def missing_scope(_authority):
        raise PermissionError("verified authorities required")
        yield

    original_scope = runtime.verified_tool_session_scope
    runtime.verified_tool_session_scope = missing_scope  # type: ignore[assignment]
    try:
        register_graph_rlm(
            mcp,
            ToolTable(ProcessAuthority(config=RuntimeConfig())),
            client_for_session=lambda session: object(),
            origins=object(),
            run_port=object(),  # type: ignore[arg-type]
        )
        with pytest.raises(PermissionError, match="verified authorities required"):
            await mcp.tools["graph_rlm"](
                GraphRlmRunRequest(task="inspect", input_text="state")
            )
    finally:
        runtime.verified_tool_session_scope = original_scope


@pytest.mark.asyncio
async def test_graph_rlm_rejects_mismatched_ambient_session() -> None:
    mcp = Mcp()

    @contextlib.contextmanager
    def mismatched_scope(_authority):
        raise PermissionError("Verified actor and GraphSession authority differ")
        yield

    original_scope = runtime.verified_tool_session_scope
    runtime.verified_tool_session_scope = mismatched_scope  # type: ignore[assignment]
    try:
        register_graph_rlm(
            mcp,
            ToolTable(ProcessAuthority(config=RuntimeConfig())),
            client_for_session=lambda session: object(),
            origins=object(),
            run_port=object(),  # type: ignore[arg-type]
        )
        with pytest.raises(PermissionError, match="authority differ"):
            await mcp.tools["graph_rlm"](
                GraphRlmRunRequest(task="inspect", input_text="state")
            )
    finally:
        runtime.verified_tool_session_scope = original_scope


@pytest.mark.spec("ARBORA-FLEET-R029.2")
def test_the_rlm_operation_is_served_outside_the_tool_table() -> None:
    """The long-context run is an operation of the registry, never an internal tool."""
    from arbora.api.ops.registry_factory import get_registry
    from arbora.mcp_server.backing.tool_specs import TOOL_SPECS_BY_NAME

    assert "graph_rlm" not in TOOL_SPECS_BY_NAME
    assert get_registry().get("rlm.run") is not None
