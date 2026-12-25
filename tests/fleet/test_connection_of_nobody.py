"""A shared connection belongs to nobody (ARBORA-FLEET-R021.4).

The connector here is a real server over HTTP. It says who called it: the subject of the
credential that arbora sent.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable, Callable, Iterator
from contextvars import ContextVar
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import jwt
import pytest
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.extensions import MethodBinding, ServerExtension

from arbora.api.domain.fleet.plan_confirmation import PlanConfirmations
from arbora.core.settings import RuntimeConfig
from arbora.fleet.child_machines import ChildState
from arbora.fleet.child_resilience import ChildRuntime
from arbora.fleet.multiplexer import MCPMultiplexer
from arbora.fleet.session_keys import ambient_session_key
from arbora.fleet.task_forwarding import TaskForwarding
from arbora.fleet.tasks_wire import (
    TASKS_EXTENSION_ID,
    TASKS_EXTENSION_REVISION,
    GetTaskParams,
    GetTaskResult,
)
from arbora.mcp_server.backing.tasks_extension import WorkItemTasksExtension
from arbora.security.actor_context import ActorContext, ActorType, use_actor
from arbora.security.forward_credential import current_actor_or_none
from arbora.security.run_token import RunTokenSigner
from arbora.security.session import GraphSession, current_session, use_session
from tests.fleet.catalog_fixture import multiplexer_from_fixture
from tests.fleet.external_support import SpyApp, mcp_app, serve

pytestmark = pytest.mark.spec("ARBORA-FLEET-R021.4")

RIGHTS = frozenset({"kg:read", "kg:write", "mcp:delegate", "mcp:discover"})
_OF_A_REQUEST: ContextVar[str] = ContextVar("of_a_request", default="nothing")


def _session(person: str) -> GraphSession:
    actor = ActorContext(
        actor_id=person,
        actor_type=ActorType.HUMAN,
        roles=tuple(RIGHTS),
        tenant_id="acme",
        authenticated=True,
    )
    return GraphSession(actor=actor, tenant="acme", scopes=RIGHTS)


class _Tasks(ServerExtension):
    """A connector that keeps tasks."""

    identifier = TASKS_EXTENSION_ID

    def settings(self) -> dict[str, Any]:
        return {"revision": TASKS_EXTENSION_REVISION}

    def methods(self) -> list[MethodBinding]:
        return [
            MethodBinding(
                method="tasks/get", params_type=GetTaskParams, handler=self._get
            )
        ]

    async def _get(self, _ctx: Any, params: GetTaskParams) -> GetTaskResult:
        moment = "2027-01-01T00:00:00Z"
        return GetTaskResult(
            task_id=params.task_id,
            status="working",
            created_at=moment,
            last_updated_at=moment,
            ttl_ms=None,
        )


@pytest.fixture
def connector() -> Iterator[tuple[str, SpyApp]]:
    server = FastMCP("notes")
    server.add_extension(_Tasks())

    @server.tool(annotations={"readOnlyHint": True})
    def echo(text: str) -> dict[str, str]:
        return {"text": text}

    @server.resource("note://one")
    def note() -> str:
        return "text"

    app = mcp_app(server)
    with serve(app) as base:
        yield f"{base}/mcp", app


def _callers(app: SpyApp) -> set[str]:
    """Who called since the last time this was asked."""
    sent = [request.get("authorization", "") for request in app.requests]
    app.requests.clear()
    tokens = [value.removeprefix("Bearer ") for value in sent]
    return {
        jwt.decode(token, options={"verify_signature": False})["sub"] if token else ""
        for token in tokens
    }


def _fleet(
    path: Path, url: str, monkeypatch: pytest.MonkeyPatch, **entry: Any
) -> MCPMultiplexer:
    monkeypatch.setenv("ARBORA_TOKEN_SECRET", "s" * 40)
    # The server library names its extensions in ``server/discover`` only, and arbora
    # greets a connector with ``initialize``. The task request itself is real.
    monkeypatch.setattr(
        TaskForwarding, "_tasks_child_capable", staticmethod(lambda _answer: True)
    )
    server = {"url": url, "transport": "streamable-http", **entry}
    config = path / "mcp_config.json"
    config.write_text(json.dumps({"mcpServers": {"notes": server}}))
    mux = multiplexer_from_fixture(config, mcp_http_allowed_private_hosts=["127.0.0.1"])
    mux.tasks._signer = RunTokenSigner(lambda: "s" * 40)
    return mux


async def _by_task(mux: MCPMultiplexer, person: str) -> Any:
    route = {"server": "notes", "revision": TASKS_EXTENSION_REVISION}
    caller = {"tenant": "acme", "owner": person, "scopes": ["kg:read"]}
    return await mux.forward_task_method(
        "tasks/get", {"taskId": "one"}, caller=caller, route=route
    )


async def _by_tool(mux: MCPMultiplexer, _person: str) -> Any:
    names = {tool.name for tool in await mux.mount_child("notes")}
    mux._exposed.update(names)  # as after ``load_tools``
    mux.session_loaded(ambient_session_key()).update(names)
    said = await mux.delegate_server_tool(
        server_name="notes", tool_name="echo", arguments={"text": "hi"}, timeout=20
    )
    return said == {"text": "hi"}


async def _by_read(mux: MCPMultiplexer, _person: str) -> Any:
    return await mux.read_server_resource(
        server_name="notes", uri="note://one", timeout=20
    )


Way = Callable[[MCPMultiplexer, str], Awaitable[Any]]


@pytest.mark.parametrize("way", [_by_task, _by_tool, _by_read])
async def test_each_person_calls_as_themselves(
    tmp_path: Path,
    connector: tuple[str, SpyApp],
    monkeypatch: pytest.MonkeyPatch,
    way: Way,
) -> None:
    mux = _fleet(tmp_path, connector[0], monkeypatch, forward_credential=True)
    try:
        for person in ("ada", "bob", "ada"):
            with use_actor(_session(person).actor), use_session(_session(person)):
                assert await way(mux, person)
            assert _callers(connector[1]) == {person}
            for runtime in mux.children.values():  # there is none to reconnect
                runtime.request_restart("test")
                await asyncio.sleep(0.5)
            assert _callers(connector[1]) == set()
        assert not mux.children
    finally:
        await mux.aclose()


@pytest.mark.parametrize("way", [_by_task, _by_tool, _by_read])
async def test_the_shared_connection_of_an_ordinary_connector_names_no_person(
    tmp_path: Path,
    connector: tuple[str, SpyApp],
    monkeypatch: pytest.MonkeyPatch,
    way: Way,
) -> None:
    mux = _fleet(tmp_path, connector[0], monkeypatch)
    try:
        for person in ("ada", "bob"):
            with use_actor(_session(person).actor), use_session(_session(person)):
                assert await way(mux, person)
        assert list(mux.children) == ["notes"]
        assert _callers(connector[1]) == {""}
    finally:
        await mux.aclose()


async def test_the_owner_of_a_connection_takes_nothing_from_the_request() -> None:
    seen: list[tuple[Any, Any, str]] = []

    async def connect(_stack: Any) -> tuple[list[Any], list[Any]]:
        seen.append((current_actor_or_none(), current_session(), _OF_A_REQUEST.get()))
        return [SimpleNamespace()], []

    runtime = ChildRuntime(
        "notes",
        connect=connect,
        restart_backoff_base=0.01,
        confirmations=PlanConfirmations(),
        config=RuntimeConfig(),
    )
    _OF_A_REQUEST.set("ada's approval")
    with use_actor(_session("ada").actor), use_session(_session("ada")):
        await runtime.start()
    with use_actor(_session("bob").actor), use_session(_session("bob")):
        assert await runtime.recover("test")
    assert runtime.state is ChildState.UP
    await runtime.aclose()
    assert seen == [(None, None, "nothing")] * 2


async def test_a_task_that_was_passed_on_is_not_passed_on_again() -> None:
    asked: list[str] = []

    async def forward(method: str, *_: Any, **__: Any) -> None:
        asked.append(method)

    tasks = WorkItemTasksExtension(
        server_id="arbora",
        task_router=SimpleNamespace(forward_task_method=forward),
        config=RuntimeConfig(),
    )
    passed_on = SimpleNamespace(
        tenant="acme",
        scopes=frozenset({"kg:read"}),
        actor=SimpleNamespace(actor_id="ada"),
    )
    with pytest.raises(Exception, match="is not passed on again") as refused:
        await tasks._forward(
            "tasks/get", GetTaskParams(task_id="one"), passed_on, {"server": "notes"}
        )
    assert not isinstance(refused.value, AttributeError | ToolError)
    assert asked == []
