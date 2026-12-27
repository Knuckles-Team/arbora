"""The routes of the A2A door on the served MCP application."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from arbora.core.agent_names import PUBLIC_CARD_PATH

from .application import ENDPOINT, create_a2a_handlers
from .authority import WorkItemA2AAuthority
from .run_events import declared_by
from .service import A2AService

if TYPE_CHECKING:
    from arbora.api.http.auth import AmbientHTTPAuthenticator
    from arbora.api.invoke.pipeline_services import InvokeServices


def register_a2a_routes(
    mcp: Any,
    *,
    service: A2AService,
    operation_services: InvokeServices,
    operation_authenticator: AmbientHTTPAuthenticator,
    task_plan_config: Any = None,
    engine_names_runs: bool = False,
    hosted_invocation: Any = None,
) -> None:
    """Serve the card and ``/a2a``; both need the registry of operations.

    A server mode without that registry has no A2A door (ARBORA-A2A-R042.2).
    """
    authority = service.authority
    if isinstance(authority, WorkItemA2AAuthority):
        authority.task_plan_config = task_plan_config
        authority.engine_names_runs = engine_names_runs
        authority.hosted_invocation = hosted_invocation
        authority.runs.declared = declared_by(operation_services.runtime)
    card_handler, rpc_handler = create_a2a_handlers(
        service=service,
        operation_services=operation_services,
        operation_authenticator=operation_authenticator,
    )
    mcp.custom_route(PUBLIC_CARD_PATH, methods=["GET"])(card_handler)
    mcp.custom_route(ENDPOINT, methods=["POST"])(rpc_handler)


__all__ = ["register_a2a_routes"]
