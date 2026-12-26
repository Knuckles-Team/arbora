"""Arbora transport adapter for AU's typed application control plane."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any, Protocol

from arbora.agent_runs import AgentRunPort
from arbora.api.contracts import (
    AgentControlPlane,
    GraphRlmRequest,
    compose_agent_control_plane,
)
from arbora.mcp_server import runtime
from arbora.mcp_server.host_caches import ToolTable
from arbora.security.run_rights import run_session

ControlPlaneFactory = Callable[..., AgentControlPlane]
ClientForSession = Callable[[Any], Any]
#: Works for a session so that the stop of all agents ends the work (ARBORA-OPS-R022.2.36).
BesideRuns = Callable[[Any, Callable[[], Awaitable[Any]]], Awaitable[Any]]


def compose_run_control_plane(
    client: Any, session: Any, *, origins: Any, run_port: AgentRunPort
) -> AgentControlPlane:
    """The control plane that runs agents through the host's own run port."""
    return compose_agent_control_plane(
        client, session, origins=origins, agent_executor=run_port
    )


class ToolRegistrar(Protocol):
    def tool(self, **kwargs: Any) -> Callable[[Any], Any]: ...


def register_graph_rlm(
    mcp: ToolRegistrar,
    tools: ToolTable,
    *,
    client_for_session: ClientForSession,
    origins: Any,
    run_port: AgentRunPort,
    beside_runs: BesideRuns,
    factory: ControlPlaneFactory = compose_run_control_plane,
) -> None:
    """Register the sole retained AU operation from verified injected inputs.

    The operation is a backing-server tool reached through ``act`` and never
    enters the host tool table (ARBORA-FLEET-R029.2): the intent router's
    candidate builder requires a capability descriptor and verb authority for
    every table member, and the skill-coverage validator keeps declared
    external dependencies out of the ToolSpec universe. ``tools`` supplies the
    verified session authority the run needs, not a table membership.
    """

    @mcp.tool(
        name="graph_rlm",
        description=(
            "Run a recursive language model through the verified agent control plane."
        ),
        tags={"arbora", "agent-control-plane", "rlm"},
    )
    async def graph_rlm(request: GraphRlmRequest) -> str:
        with (
            runtime.verified_tool_session_scope(tools.authority) as person,
            run_session(person) as session,
        ):
            control_plane = factory(
                client_for_session(session), session, origins=origins, run_port=run_port
            )
            result = await beside_runs(
                session, partial(control_plane.graph_rlm, request)
            )
        return result.model_dump_json()


__all__ = ["register_graph_rlm"]
