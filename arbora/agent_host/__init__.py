"""First-party connector agent host (ARBORA-HOST-R009, MERISTEM-BOUNDARY-R015).

A fleet connector's ``agent_server.py`` previously called
the retired harness server factory to start a standalone HTTP/A2A
listener for its pydantic-graph agent -- the last harness import
in about 60 connectors. This module gives Arbora the same call signature so
a connector can depend on Arbora (already downstream of meristem in
the composition order) instead of importing meristem directly.

Scope of this first increment (the MERISTEM-BOUNDARY-R015 pilot slice): Arbora
owns the HTTP shell -- health, agent-card discovery, and a bounded A2A
``message/send`` exchange. Agent/model construction stays with
meristem's public API (``meristem.graph.create_graph_agent`` /
``initialize_graph_from_workspace`` and ``meristem.graph.execute_graph``),
which remains the agent orchestration authority per both repositories'
``AGENTS.md``. Deliberately NOT ported in this increment, matching
ARBORA-HOST-R009's own scope cut:

- the Medulla-backed broker/durable task store AU's ``protocols/a2a_epistemic``
  implements (a second task store is not created here either -- a task is a
  single bounded run, not a durable resource);
- the Agent Client Protocol adapter (stays with the agent runtime's harness
  integration per ARBORA-HOST-R009);
- the multi-worker gateway fork/spawn pool and the terminal UI launcher.

See ``plans/refactor/reconciliation-20261006/FLEET-SDK-MIGRATION-RECIPE.md``
for the connector migration recipe and the follow-up work this first slice
leaves open.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel

from arbora.agent_host.log_access import HostLogAccess
from arbora.agent_host.log_routes import register_host_log_routes
from arbora.agent_host.log_runtime import HostLogRuntime, register_host_log_runtime
from arbora.agent_host.start_admission import HostStartContext, check_host_start
from arbora.agent_host.start_configuration import (
    HostRuntimeResources,
    HostStartConfiguration,
    check_runtime_configuration,
    check_start_configuration,
)

logger = logging.getLogger(__name__)

__all__ = ["HostInterfaceUnavailable", "build_agent_host_app", "create_agent_server"]


class HostInterfaceUnavailable(RuntimeError):
    """An explicitly requested client interface has no authenticated handoff."""

    reason = "client_unavailable"


#: ``(graph, graph_config, query) -> result dict`` -- the default calls the
#: meristem protocol-agnostic execution port; tests inject a stub so
#: they do not require a live model or MCP transport.
AgentExecutor = Callable[[Any, dict, str], dict]


def _default_executor(ports: Any = None) -> AgentExecutor:
    """The executor that runs one query through meristem's public execution port.

    ``ports`` is the host's ``HostPorts`` record; ``None`` runs on the harness's empty one.
    """

    def run(graph: Any, graph_config: dict, query: str) -> dict:
        import asyncio

        from meristem.graph import execute_graph

        return asyncio.run(execute_graph(graph, graph_config, query, ports=ports))

    return run


def _extract_text(message: dict[str, Any]) -> str:
    parts = message.get("parts")
    if not isinstance(parts, list):
        return ""
    return "".join(
        str(part.get("text", ""))
        for part in parts
        if isinstance(part, dict) and part.get("kind", "text") == "text"
    )


def _result_text(result: dict[str, Any]) -> str:
    for key in ("output", "content", "result", "response"):
        value = result.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


class _A2ARequest(BaseModel):
    """JSON-RPC envelope for the bounded ``/a2a`` exchange.

    Defined at module scope (not nested in :func:`build_agent_host_app`) so
    FastAPI's request-model resolution -- which, under
    ``from __future__ import annotations``, resolves a parameter's string
    annotation against the enclosing function's *module* globals -- can find
    it; a class nested inside the builder function is invisible to that
    lookup and silently falls back to treating the parameter as a query
    param instead of a JSON body.
    """

    jsonrpc: str = "2.0"
    method: str
    params: dict[str, Any] | None = None
    id: int | str | None = None


def build_agent_host_app(
    *,
    graph: Any,
    graph_config: dict,
    name: str | None = None,
    description: str | None = None,
    executor: AgentExecutor | None = None,
    host_logs: HostLogAccess | None = None,
    host_log_runtime: HostLogRuntime | None = None,
    host_start: HostStartContext | None = None,
    host_configuration: HostStartConfiguration | None = None,
    host_runtime: HostRuntimeResources | None = None,
    ports: Any = None,
):
    """Build the FastAPI app that hosts one connector agent.

    ``graph``/``graph_config`` are the bundle ``meristem.graph.create_graph_agent``
    or ``meristem.graph.initialize_graph_from_workspace`` already returns --
    callers keep using those AU entry points for construction; only the HTTP
    hosting moves here.
    """
    from contextlib import asynccontextmanager

    from fastapi import FastAPI

    run_executor = executor if executor is not None else _default_executor(ports)
    agent_name = name or "Agent"
    agent_description = description or ""

    checked_start = None
    if any(
        value is not None for value in (host_start, host_configuration, host_runtime)
    ):
        if host_start is None or host_configuration is None or host_runtime is None:
            raise PermissionError("configuration_unavailable")
        actual = (graph, graph_config, executor, host_logs, host_log_runtime)
        expected = (
            host_runtime.graph,
            host_runtime.graph_config,
            host_runtime.executor,
            host_runtime.host_logs,
            host_runtime.host_log_runtime,
        )
        if any(
            value is not supplied
            for value, supplied in zip(actual, expected, strict=True)
        ):
            raise PermissionError("configuration_unavailable")
        checked_start = check_runtime_configuration(
            host_start,
            host_configuration,
            host_runtime,
            resources=(graph, graph_config, executor, host_logs, host_log_runtime),
            unused_arguments={},
        )

    @asynccontextmanager
    async def lifespan(application):
        if checked_start is not None:
            assert (
                host_start is not None
                and host_configuration is not None
                and host_runtime is not None
            )
            await host_start.revalidate_runtime(
                checked_start, host_configuration, host_runtime
            )
            application.state.admitted_host_start = checked_start
        try:
            yield
        finally:
            if checked_start is not None:
                del application.state.admitted_host_start

    app = FastAPI(title=agent_name, lifespan=lifespan)
    if host_log_runtime is not None:
        if host_logs is not None:
            raise ValueError("one host log composition required")
        host_logs = host_log_runtime.access
        register_host_log_runtime(app, host_log_runtime)
    register_host_log_routes(
        app, host_logs, metadata_required=_serves_terminal(host_runtime)
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/.well-known/agent-card.json")
    def agent_card() -> dict[str, Any]:
        return {
            "name": agent_name,
            "description": agent_description,
            "protocolVersion": "0.3.0",
            "capabilities": {"streaming": False, "pushNotifications": False},
            "skills": [],
        }

    @app.post("/a2a")
    def a2a_rpc(request: _A2ARequest) -> dict[str, Any]:
        if request.method != "message/send":
            # No durable task store is created here (ARBORA-HOST-R009 does
            # not port AU's second broker), so there is nothing for
            # ``tasks/get``/``tasks/cancel`` to look up yet.
            return {
                "jsonrpc": "2.0",
                "id": request.id,
                "error": {"code": -32601, "message": "method not found"},
            }

        params = request.params or {}
        message = params.get("message")
        if not isinstance(message, dict):
            return {
                "jsonrpc": "2.0",
                "id": request.id,
                "error": {"code": -32602, "message": "invalid params"},
            }

        query = _extract_text(message)
        try:
            result = run_executor(graph, graph_config, query)
        except Exception:  # A2A boundary is fail-closed
            logger.warning("agent_host: execution failed", exc_info=True)
            return {
                "jsonrpc": "2.0",
                "id": request.id,
                "error": {"code": -32000, "message": "agent execution failed"},
            }

        reply_text = _result_text(result)
        task_id = str(uuid.uuid4())
        return {
            "jsonrpc": "2.0",
            "id": request.id,
            "result": {
                "id": task_id,
                "kind": "task",
                "status": {"state": "completed"},
                "history": [
                    message,
                    {
                        "kind": "message",
                        "role": "agent",
                        "parts": [{"kind": "text", "text": reply_text}],
                        "messageId": str(uuid.uuid4()),
                    },
                ],
            },
        }

    return app


def _admit_start(
    host_start: HostStartContext | None,
    configuration: HostStartConfiguration,
    host_runtime: HostRuntimeResources | None,
    resources: tuple[object, ...],
    unused_arguments: dict[str, Any],
) -> Any:
    """Check the declared inputs, and admit the borrowed runtime when one is supplied.

    Returns the admitted start for a borrowed runtime, else ``None`` after the
    selection check.
    """
    if host_runtime is not None:
        return check_runtime_configuration(
            host_start,
            configuration,
            host_runtime,
            resources=resources,
            unused_arguments=unused_arguments,
        )
    check_start_configuration(
        host_start,
        configuration,
        resources=resources,
        unused_arguments=unused_arguments,
    )
    check_host_start(
        host_start,
        workspace=configuration.workspace,
        terminal=configuration.enable_terminal_ui,
        web=configuration.enable_web_ui,
        web_logs=configuration.enable_web_logs,
    )
    return None


def _serves_terminal(host_runtime: HostRuntimeResources | None) -> bool:
    """Whether the admitted runtime carries a terminal client."""
    return host_runtime is not None and callable(host_runtime.terminal_client)


def _runs_terminal(
    host_runtime: HostRuntimeResources | None,
    host_start: HostStartContext | None,
    terminal: bool,
    web: bool | None,
) -> bool:
    """A terminal-only launch whose admitted runtime has a terminal client."""
    return (
        _serves_terminal(host_runtime)
        and host_start is not None
        and terminal
        and not web
    )


def _managed_web_launch(
    host_runtime: HostRuntimeResources | None,
    host_start: HostStartContext | None,
    terminal: bool,
    web: bool | None,
    web_logs: bool,
) -> tuple[HostStartContext, HostRuntimeResources] | None:
    if host_runtime is None or host_start is None:
        return None
    if not _runs_managed_web(host_runtime, host_start, terminal, web, web_logs):
        return None
    return host_start, host_runtime


def _terminal_launch(
    host_runtime: HostRuntimeResources | None,
    host_start: HostStartContext | None,
    terminal: bool,
    web: bool | None,
) -> tuple[HostStartContext, HostRuntimeResources] | None:
    if host_runtime is None or host_start is None:
        return None
    if not _runs_terminal(host_runtime, host_start, terminal, web):
        return None
    return host_start, host_runtime


def _runs_managed_web(
    host_runtime: HostRuntimeResources | None,
    host_start: HostStartContext | None,
    terminal: bool,
    web: bool | None,
    web_logs: bool,
) -> bool:
    """A web-only launch over a borrowed web application and no log composition."""
    return (
        host_runtime is not None
        and host_start is not None
        and web is True
        and not terminal
        and not web_logs
        and callable(host_runtime.web_application)
        and host_runtime.host_logs is None
        and host_runtime.host_log_runtime is None
    )


def create_agent_server(
    *,
    graph: Any | None = None,
    graph_config: dict | None = None,
    tag_prompts: dict[str, str] | None = None,
    tag_env_vars: dict[str, str] | None = None,
    graph_name: str = "GraphAgent",
    mcp_url: str | None = None,
    mcp_config: str | None = None,
    router_model: str | None = None,
    agent_model: str | None = None,
    min_confidence: float = 0.0,
    host: str | None = "127.0.0.1",
    port: int | None = 9000,
    name: str | None = None,
    system_prompt: str | None = None,
    workspace: str | None = None,
    executor: AgentExecutor | None = None,
    host_logs: HostLogAccess | None = None,
    host_log_runtime: HostLogRuntime | None = None,
    enable_terminal_ui: bool = False,
    enable_web_ui: bool | None = None,
    enable_web_logs: bool = False,
    host_start: HostStartContext | None = None,
    host_runtime: HostRuntimeResources | None = None,
    **_unused_au_hosting_kwargs: Any,
) -> None:
    """Build and serve a connector agent -- the Arbora-hosted replacement for
    the retired harness server factory.

    Call signature intentionally mirrors AU's: a connector's
    ``agent_server.py`` passes the same keyword arguments it already builds
    from ``create_agent_parser()``. Agent construction, when no ``graph``/
    ``graph_config`` bundle is supplied, still goes through AU's public graph
    builder (that is meristem's retained authority, not a duplicate
    host); only the uvicorn/FastAPI serving shell is Arbora's own.

    ``**_unused_au_hosting_kwargs`` absorbs Meristem-hosting-only arguments a
    caller may still pass during migration (``debug``, ``enable_otel``,
    ``a2a_broker``, ...) that this first increment does not
    yet implement; see the migration recipe for current parity gaps. Notably
    ``provider``/``model_id``/``base_url``/``api_key`` (the default-LLM
    selection AU's own hosting shell forwards into its server config) land
    here too and are not yet wired into graph construction -- a tracked
    parity gap, not a silent behavior match.
    """
    selections = (enable_terminal_ui, enable_web_logs)
    if any(type(value) is not bool for value in selections) or (
        enable_web_ui is not None and type(enable_web_ui) is not bool
    ):
        raise ValueError("invalid_launch")
    selected_interface = enable_terminal_ui or enable_web_ui or enable_web_logs
    if host_runtime is not None and not selected_interface:
        raise ValueError("runtime_requires_selected_interface")
    if selected_interface:
        configuration = HostStartConfiguration(
            workspace=workspace,
            tag_prompts=tag_prompts,
            tag_env_vars=tag_env_vars,
            graph_name=graph_name,
            mcp_url=mcp_url,
            mcp_config=mcp_config,
            router_model=router_model,
            agent_model=agent_model,
            min_confidence=min_confidence,
            host=host,
            port=port,
            name=name,
            system_prompt=system_prompt,
            enable_terminal_ui=enable_terminal_ui,
            enable_web_ui=enable_web_ui,
            enable_web_logs=enable_web_logs,
        )
        checked = _admit_start(
            host_start,
            configuration,
            host_runtime,
            (graph, graph_config, executor, host_logs, host_log_runtime),
            _unused_au_hosting_kwargs,
        )
        web_launch = _managed_web_launch(
            host_runtime,
            host_start,
            enable_terminal_ui,
            enable_web_ui,
            enable_web_logs,
        )
        if web_launch is not None:
            host_start, host_runtime = web_launch
            import uvicorn

            from arbora.agent_host.managed_web import ManagedWebApplication

            managed_app = ManagedWebApplication(
                host_start, checked, configuration, host_runtime
            )
            uvicorn.run(
                managed_app,
                host=host if host is not None else "127.0.0.1",
                port=port if port is not None else 9000,
                lifespan="on",
                access_log=False,
            )
            return
        terminal_launch = _terminal_launch(
            host_runtime, host_start, enable_terminal_ui, enable_web_ui
        )
        if terminal_launch is not None:
            host_start, host_runtime = terminal_launch
            from arbora.agent_host.terminal_host import run_terminal_host

            run_terminal_host(
                context=host_start,
                admitted=checked,
                configuration=configuration,
                runtime=host_runtime,
            )
            return
        raise HostInterfaceUnavailable("client_unavailable")

    if graph is None or graph_config is None:
        from meristem.graph import (
            create_graph_agent,
            initialize_graph_from_workspace,
        )

        if tag_prompts:
            graph, graph_config = create_graph_agent(
                tag_prompts=tag_prompts,
                tag_env_vars=tag_env_vars,
                mcp_url=mcp_url,
                mcp_config=mcp_config,
                name=graph_name,
                router_model=router_model,
                agent_model=agent_model,
                min_confidence=min_confidence,
            )
        else:
            graph, graph_config = initialize_graph_from_workspace(
                mcp_config=mcp_config,
                router_model=router_model,
                agent_model=agent_model,
                workspace=workspace,
            )

    app = build_agent_host_app(
        graph=graph,
        graph_config=graph_config,
        name=name,
        description=system_prompt,
        executor=executor,
        host_logs=host_logs,
        host_log_runtime=host_log_runtime,
    )

    import uvicorn

    uvicorn.run(app, host=host or "127.0.0.1", port=port or 9000)
