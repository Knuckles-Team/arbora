"""The host of a connector's terminal and web interface (ARBORA-HOST-R009).

It serves the health check and the logs of one admitted start, and runs the interface that
the start names. It answers no agent protocol: agents run in arbora, and an agent of another
system reaches them at the one A2A address of arbora (ARBORA-A2A-R042.1).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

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

__all__ = ["HostInterfaceUnavailable", "build_agent_host_app", "create_agent_server"]


_NO_INTERFACE = (
    "client_unavailable: this start names no interface. An agent runs in arbora; "
    "reach it at the A2A address of arbora."
)


class HostInterfaceUnavailable(RuntimeError):
    """An explicitly requested client interface has no authenticated handoff."""

    reason = "client_unavailable"


#: ``(graph, graph_config, query) -> result dict``: a part of the admitted runtime.
AgentExecutor = Callable[[Any, dict, str], dict]


def build_agent_host_app(
    *,
    graph: Any,
    graph_config: dict,
    name: str | None = None,
    executor: AgentExecutor | None = None,
    host_logs: HostLogAccess | None = None,
    host_log_runtime: HostLogRuntime | None = None,
    host_start: HostStartContext | None = None,
    host_configuration: HostStartConfiguration | None = None,
    host_runtime: HostRuntimeResources | None = None,
):
    """The app that one start serves: its health and its logs."""
    from contextlib import asynccontextmanager

    from fastapi import FastAPI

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

    app = FastAPI(title=name or "Agent", lifespan=lifespan)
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
    """Serve the terminal or the web interface of one admitted start.

    ``**_unused_au_hosting_kwargs`` are arguments of older callers; an admitted start
    refuses them by name.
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

    raise HostInterfaceUnavailable(_NO_INTERFACE)
