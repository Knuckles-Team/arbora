"""Real served startup/run-loop/journal acceptance with synthetic model/EG/browser.

Requires the locked test+WebUI extras, no external service or credentials. The
browser transport is an in-process attended responder, not a rendered browser;
this does not prove authenticated WebUI HTTP/WebSocket admission or live EG
storage. Actual FastMCP/SDK lifespans, native tools and consent checks are used.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, field, replace
from functools import partial
from typing import Any

import pytest
from meristem.graph import default_run_plan
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel

from arbora.access.action_policy import ActionPolicies
from arbora.access.approval import ApprovalDecisions
from arbora.agent_runs import AgentRunPort
from arbora.api.contracts.agent_control_contracts import AgentExecutionRequest
from arbora.api.domain.fleet.catalog_reader import DeferredFleetCatalogReader
from arbora.browser_control.browser_control_client import (
    ControlConfirmMessage,
    ControlResultMessage,
    ControlResultStatus,
)
from arbora.browser_control.browser_control_runtime import dispatch_browser_operation
from arbora.core.settings import RuntimeConfig
from arbora.fleet import shared_multiplexer
from arbora.fleet.state import FleetState
from arbora.mcp_server import runtime
from arbora.mcp_server.composition import install_gateway_application
from arbora.mcp_server.fleet_composition import LateFleetGateway, session_key
from arbora.mcp_server.harness_ports import build_host_ports
from arbora.mcp_server.host_context import compose_host_context
from arbora.mcp_server.registration import FleetMCPBinding, register_mcp_tools
from arbora.mcp_server.served_invocation import (
    compose_served_invocation,
)
from arbora.mcp_server.server import _attach_fleet_runtime, _bind_served_fleet
from arbora.mcp_server.webui_mcp_delegation import webui_mcp_delegation_helpers
from arbora.run_origin import RunOriginRegistry
from arbora.security import request_identity
from arbora.security.actor_context import use_actor
from arbora.security.key_cache import JwksCache
from arbora.security.session import use_session
from tests._checked_agent import checked_agent
from tests._support import FixedEngineHandles
from tests.browser_control.test_browser_control_service import _setup
from tests.browser_control.test_browser_proposals import (
    _request,
    _response,
)
from tests.fleet.test_attended_proposal_effect_owner import EffectClient
from tests.schema_pins import SchemaPins
from tests.test_native_run_scope import CLAIM, scope
from tests.test_served_operation_api import FakePool

#: The served host's ports slot of the running journey.
_PORTS: Any = None
#: The served host's own browser state: the service must register on the same
#: state the composed ``browser_control`` binding dispatches through.
_BROWSER: Any = None


@contextmanager
def _registered(service: Any) -> Iterator[None]:
    _BROWSER.register(service)
    _BROWSER.bind_owner(service)
    try:
        yield
    finally:
        _BROWSER.unregister(service)


pytestmark = [pytest.mark.asyncio, pytest.mark.spec("ARBORA-FLEET-R015")]


def _isolate_registration(monkeypatch: pytest.MonkeyPatch, client: Any) -> None:
    monkeypatch.setattr(shared_multiplexer, "_served", None)
    monkeypatch.setenv("MCP_FLEET_REGISTRATION", "false")


def _session(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("AUTH_JWT_AUDIENCE", "arbora-fixture")
    monkeypatch.setenv("KG_POLICY_VERSION", "test-1")
    return request_identity.mint_graph_session(
        request_identity.actor_from_claims(
            {
                "sub": "browser-user",
                "email": "synthetic@example.invalid",
                "tenant_id": "tenant:one",
                "scope": "kg:read kg:write mcp:discover mcp:delegate",
                "roles": ["user"],
                "exp": int(time.time()) + 600,
            },
            RuntimeConfig(),
        ),
        RuntimeConfig(),
    )


@asynccontextmanager
async def _served(
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[tuple[Any, list[Any], Any]]:
    session, client = _session(monkeypatch), EffectClient()
    _isolate_registration(monkeypatch, client)
    host = compose_host_context(FixedEngineHandles(client))
    late = LateFleetGateway()
    invocation = compose_served_invocation(
        config=RuntimeConfig(),
        keys=JwksCache(RuntimeConfig()),
        pool=FakePool(client),
        graph=session.graph,
        process_session=lambda: session,
        action_policies=ActionPolicies(),
        bindings={
            "browser_control": partial(dispatch_browser_operation, host.browser),
            "fleet_gateway": late,
            "task_plan_schema_pins": SchemaPins(),
        },
        fleet_effect=late.effect,
    )
    fleet = FleetState()
    install_gateway_application(
        invocation,
        gateway=host.gateway,
        fleet=fleet,
        approvals=ApprovalDecisions(),
        engine_provider=host.engine.served,
        caches=host.caches,
    )
    _args, mcp, middlewares = runtime._build_server(
        bootstrap=False, invocation=invocation, host=host
    )
    for middleware in middlewares:
        mcp.add_middleware(middleware)
    reader = DeferredFleetCatalogReader()
    mux = _attach_fleet_runtime(mcp, reader, fleet, host.authority)
    # The resident surface the served process attaches at startup
    # (ARBORA-OPS-R035.2): the six verbs exist as MCP tools only through it.
    _bind_served_fleet(invocation, mux, reader)
    projection = host.caches.tools.projection
    assert projection is not None
    await register_mcp_tools(
        mcp,
        mux,
        FleetMCPBinding(projection, late.ops, session_key),
    )
    events: list[Any] = []
    # The served host's record, with the plan decision and the event sink the
    # journey observes in place of the engine-backed ones.
    ports = build_host_ports(host, multiplexer=mux)
    host.runs.ports.bind(
        replace(
            ports,
            decide=lambda request: default_run_plan(
                request, {"agent_model": "synthetic"}
            ),
            events=events.append,
        )
    )
    global _PORTS, _BROWSER
    _PORTS = host.runs.ports
    _BROWSER = host.browser
    try:
        async with mcp._lifespan_manager():
            with use_actor(session.actor), use_session(session):
                yield session, events, host.caches.tools
    finally:
        await mux.aclose()


def _succeeded(content: object) -> bool:
    return isinstance(content, dict) and content.get("ok") is True


@dataclass
class _Model:
    payload: dict[str, Any]
    key: str
    repeat: bool
    observed: list[Any] = field(default_factory=list)

    def __call__(self, messages: Any, info: Any) -> ModelResponse:
        returns = [
            part
            for message in messages
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        self.observed.extend(part.content for part in returns)
        if not returns or (
            self.repeat and len(returns) == 1 and _succeeded(returns[-1].content)
        ):
            return ModelResponse(
                parts=[
                    ToolCallPart(
                        "act",
                        {
                            "op": "browser.request_call",
                            "params": {"payload": self.payload},
                            "idempotency_key": self.key,
                        },
                    )
                ]
            )
        return ModelResponse(parts=[TextPart("proposal finished")])


async def _run(session: Any, run_id: str) -> Any:
    with scope(
        run_id=run_id,
        session=session,
        claim={**CLAIM, "tenant": session.tenant},
        definition=checked_agent("webui-assistant"),
    ):
        return await AgentRunPort(
            origins=RunOriginRegistry(), ports=_PORTS, config=RuntimeConfig()
        ).execute_agent(
            AgentExecutionRequest(
                agent_name="webui-assistant",
                task="request synthetic attended browser action",
                run_id=run_id,
                allowed_tools=("find", "act"),
            ),
            session=session,
        )


async def _message(sent: list[Any], kind: str, run: asyncio.Task[Any]) -> Any:
    async with asyncio.timeout(20):
        while True:
            message = next((item for item in sent if item.type == kind), None)
            if message is not None:
                return message
            if run.done():
                raise AssertionError(f"agent ended before {kind}: {run.result()}")
            await asyncio.sleep(0.01)


async def _human_accepts(
    connection: Any, sent: list[Any], run: asyncio.Task[Any], mutation: bool
) -> None:
    prompt = await _message(sent, "control.proposal_request", run)
    assert prompt.requester_agent == "webui-assistant"
    assert not any(item.type == "control.call" for item in sent)
    await connection.receive(_response(prompt))
    if mutation:
        confirmation = await _message(sent, "control.confirmation_request", run)
        assert not any(item.type == "control.call" for item in sent)
        await connection.receive(
            ControlConfirmMessage(
                call_id=confirmation.call_id,
                confirmation_digest=confirmation.confirmation_digest,
            )
        )
    call = await _message(sent, "control.call", run)
    await connection.receive(
        ControlResultMessage(
            call_id=call.call_id,
            status=ControlResultStatus.SUCCEEDED,
            result={"ok": True},
        )
    )
    assert (await asyncio.wait_for(run, 15)).output == "proposal finished"


async def _assert_replays(
    session: Any, run_id: str, model: _Model, sent: list[Any], cancel: bool
) -> None:
    before = len(sent)
    if cancel:
        await _run(session, run_id)
        assert model.observed[-1]["error"]["code"] == "INDETERMINATE"
    else:
        assert model.observed[-1]["ok"] is True
        assert model.observed[-1] == model.observed[-2]
        assert sum(item.type == "control.call" for item in sent) == 1
    assert len(sent) == before
    await _run(session, "foreign-" + run_id)
    assert model.observed[-1]["error"]["code"] == "INVALID_ARGUMENT"
    assert len(sent) == before


async def _journey(session: Any, label: str, mutation: bool, cancel: bool) -> None:
    service, connection, engine, sent, tool = await _setup(session, mutation=mutation)
    model = _Model(_request(session, tool).model_dump(mode="json"), label, not cancel)
    _PORTS.bind(replace(_PORTS.current(), models=lambda _id: FunctionModel(model)))
    run_id = "journey-" + label
    with _registered(service):
        task = asyncio.create_task(_run(session, run_id))
        try:
            if cancel:
                await _message(sent, "control.proposal_request", task)
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
                assert not any(item.type == "control.call" for item in sent)
            else:
                await _human_accepts(connection, sent, task, mutation)
            await _assert_replays(session, run_id, model, sent, cancel)
            assert engine.browser_control_state.claim_count == (0 if cancel else 1)
            assert sent[-1].type == "control.proposal_withdrawn"
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await connection.disconnect("test_finished")


async def test_actual_agent_journal_consent_replay_cancel_and_lifecycle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with monkeypatch.context() as scoped:
        async with _served(scoped) as (session, events, tools):
            helpers = webui_mcp_delegation_helpers(tools)
            inventory = await helpers["list_mcp_server_tools"](server_name="arbora")
            assert {"find", "act"} <= {item["name"] for item in inventory}
            refused = await helpers["call_mcp_tool"](
                server_name="arbora",
                tool_name="act",
                arguments={"op": "browser.execute_call", "params": {"payload": {}}},
            )
            assert refused["error"]["code"] == "SURFACE_NOT_ALLOWED"
            for label, mutation, cancel in (
                ("read", False, False),
                ("mutation", True, False),
                ("cancelled", False, True),
            ):
                await _journey(session, label, mutation, cancel)
            assert any(event["type"] == "tool_call" for event in events)
