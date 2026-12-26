"""Typed AU control-plane composition tests."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from meristem.rlm.telemetry import classify_failure
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.usage import RunUsage, UsageLimits

from arbora.api.contracts.agent_control_plane import GraphRlmRunRequest, limit_in_words
from arbora.api.ops.agents import handle_rlm
from arbora.api.ops.ports import PORTS_BINDING, OperationPorts
from arbora.api.ops.registry_factory import get_registry
from arbora.core.settings import RuntimeConfig
from arbora.mcp_server import runtime
from arbora.mcp_server.agent_control import register_graph_rlm
from arbora.mcp_server.host_caches import ToolTable
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.process_authority import ProcessAuthority
from arbora.security.run_rights import without_approvals
from arbora.security.session import (
    GraphSession,
    current_session,
    resolve_session,
    use_session,
)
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


async def _works(_session: Any, work: Any) -> Any:
    """No agent of the person is stopped."""
    return await work()


async def _no_limit() -> dict[str, Any]:
    return {"text": "no limit set"}


REQUEST = {"action": "run", "task": "inspect", "input_text": "state"}


class _Client:
    """The engine client as far as the control plane binds the caller to it."""

    def use_verified_context(self, _claims: Any) -> Any:
        return nullcontext()


@pytest.fixture
def programs(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    """The session in which each program started, behind the real control plane."""
    seen: list[Any] = []

    async def run_rlm(*_given: Any, **_ports: Any) -> dict[str, Any]:
        seen.append(resolve_session(required_scope="kg:read"))
        return {"ok": True, "result": "done"}

    monkeypatch.setattr("meristem.rlm.run_rlm", run_rlm)
    return seen


async def test_the_program_of_a_run_decides_no_approval(programs: list[Any]) -> None:
    """ARBORA-IDENTITY-R004.1: it works for the person and is not that person."""
    mcp, person = Mcp(), approver()
    table = ToolTable(ProcessAuthority(config=RuntimeConfig()))
    table.authority.bind_session(person)
    register_graph_rlm(
        mcp,
        table,
        client_for_session=lambda _session: _Client(),
        origins=object(),
        run_port=object(),  # type: ignore[arg-type]
        beside_runs=_works,
    )
    answer = await mcp.tools["graph_rlm"](GraphRlmRunRequest.model_validate(REQUEST))
    assert json.loads(answer)["result"] == "done", answer
    assert programs == [without_approvals(person)]
    assert not DECIDING & programs[0].scopes


async def test_the_served_program_decides_no_approval(programs: list[Any]) -> None:
    ports = replace(OperationPorts.unbound(), run_executors=lambda **_ports: object())
    services = {
        PORTS_BINDING: ports,
        "run_origins": object(),
        "config": RuntimeConfig(),
        "a2a": SimpleNamespace(
            authority=SimpleNamespace(beside_runs=_works, budget_here=_no_limit)
        ),
    }
    person = approver()
    context: Any = SimpleNamespace(
        caller=SimpleNamespace(session=person), client=_Client(), services=services
    )
    op = get_registry().get("rlm.run")
    assert op is not None
    with use_session(person):
        op = get_registry().get("rlm.run")
        assert op is not None
        answer = await handle_rlm(context, {"request": REQUEST}, op)
        assert current_session() is person
    assert answer["value"]["result"] == "done", answer
    assert programs == [without_approvals(person)]


def _verified_session() -> GraphSession:
    actor = ActorContext(
        actor_id="rlm-user",
        actor_type=ActorType.HUMAN,
        roles=("user",),
        tenant_id="tenant-a",
        authenticated=True,
        used_by=SessionUse.REQUEST,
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
        beside_runs=_works,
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
            beside_runs=_works,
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
            beside_runs=_works,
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


def _over(limits: UsageLimits, used: RunUsage) -> str:
    with pytest.raises(UsageLimitExceeded) as over:
        limits.check_before_request(used)
    return str(over.value)


@pytest.mark.spec("ARBORA-A2A-R043.11")
def test_a_program_names_the_limit_that_ended_it() -> None:
    """The words are those of the libraries, so a change of them shows here."""
    requests = _over(UsageLimits(request_limit=50), RunUsage(requests=50))
    said = limit_in_words(requests)
    assert said and "limit of 50 for request" in said and "smaller part" in said
    tokens = _over(UsageLimits(input_tokens_limit=9), RunUsage(input_tokens=10))
    assert "limit of 9 for input tokens" in str(limit_in_words(tokens))
    too_long = "This model's maximum context length is 262144 tokens"
    assert "than the model takes at once" in str(limit_in_words(too_long))
    assert "time limit" in str(limit_in_words("", classify_failure(TimeoutError())))
    assert limit_in_words("the connection was refused", "unknown") is None
