"""Explicit shared invocation dependencies for the native serving lifecycle."""

import logging
from collections.abc import AsyncIterator, Callable, Coroutine, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from arbora.api.http.auth import AmbientHTTPAuthenticator
from arbora.api.invoke.pipeline import OperationRefused, invoke
from arbora.api.invoke.pipeline_services import InvokeServices
from arbora.api.invoke.steps import RequestCaller
from arbora.core.task_plan_config import TaskPlanConfig
from arbora.mcp_server.task_plan import evaluate_task_plan
from arbora.observability.start_machine import ArboraStart

logger = logging.getLogger(__name__)


def _provider_return(page: Any) -> Any:
    """Where the provider sends a person back who confirms a held plan."""
    from starlette.routing import Route

    from arbora.api.http.console_confirm import callback_route
    from arbora.identity.ports import FRESH_CALLBACK

    return Route(FRESH_CALLBACK, callback_route(page), methods=["GET"])


def _live_and_end_together(mcp: Any, app: Any) -> None:
    """Run the lifespan of a mounted application; its server does not do that itself.

    The application ends first, while the services that its last work needs are there.
    """
    of_the_server = mcp._lifespan

    @asynccontextmanager
    async def lifespan(server: Any) -> AsyncIterator[Any]:
        async with of_the_server(server) as state, app.router.lifespan_context(app):
            yield state

    mcp._lifespan = lifespan


@dataclass(frozen=True)
class HostedInvocation:
    """Retain one admitted service bundle and its request authenticator.

    The trusted embedding application supplies real owner dependencies. This
    object neither mints process authority nor fills absent effect owners.
    """

    services: InvokeServices
    authenticator: AmbientHTTPAuthenticator
    task_plan_config: TaskPlanConfig | None = None
    browser_boundary: Any = None
    #: Process-lifecycle work the server lifespan awaits under the process
    #: authority before serving (the task-plan schema publication). No request
    #: path reaches it.
    process_startup: Callable[[], Coroutine[Any, Any, Any]] | None = None
    #: Host-owned schedulers (``async run(should_stop)``), started with the
    #: process on :class:`~arbora.mcp_server.background.BackgroundHost`.
    background_services: tuple[Any, ...] = ()
    #: Whether the host still publishes the named components of its own.
    publication_waits: Callable[[str], bool] = lambda _name: False
    #: Why a shipped agent is not in the library.
    agents_missing: Callable[[], str] = lambda: "agent_not_set_up"
    #: Where the start of this process is (ARBORA-HOST-R051.1).
    start: ArboraStart = field(default_factory=ArboraStart)
    #: ``(method, params, tenant)`` to the decoded engine answer as the host service
    #: identity; the host's run ports stage blobs through it.
    engine_send: Any = None
    #: The per-tenant service caller of the host's own background work; the gateway's
    #: latency evidence is written through it (ARBORA-HOST-R039.4.1).
    service_callers: Any = None
    #: The caller tenant's published feature-schema pin, and the identity the engine
    #: sees on ``engine_send``; the A2A door's ``Decide`` port binds both (R005.4).
    decision_feature_schema: Callable[[str], Mapping[str, Any]] | None = None
    decision_principal: Callable[[], str] | None = None
    #: ``(tenant, question_id)`` to the published ranking-question schema pin, or
    #: ``None`` while unpublished (``find`` then answers the floor).
    ranking_feature_schema: Callable[[str, str], Mapping[str, Any] | None] | None = None
    #: The host tenant the capability-ranking questions are asked for (R083.5).
    decision_tenant: Callable[[], str] | None = None
    #: The SCIM ports (credentials, identity port, audit) the composition root built, or
    #: ``None`` when no SCIM credential is delivered; the API application mounts them.
    scim_ports: Any = None
    #: The engine ``Decide`` seam of the host (``kind, params, tenant`` to the record); the
    #: credential reuse ports bind it (ARBORA-IDENTITY-R023.3).
    decide_ask: Any = None
    #: The graph the engine ``Decide`` questions that read the graph name.
    decision_graph: str = ""
    #: Readiness probes the composition built (name to probe); the host binds them
    #: into its health state.
    health_probes: Mapping[str, Callable[..., Any]] = field(default_factory=dict)
    #: The signed code-host delivery admitter, or ``None`` when no source is declared;
    #: the host binds it into its ingress slot.
    signed_ingress: Any = None
    #: Which connection holds each open coding session, for all listeners of the process.
    session_holders: dict[Any, Any] = field(default_factory=dict, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.services, InvokeServices) or not isinstance(
            self.authenticator, AmbientHTTPAuthenticator
        ):
            raise TypeError("shared services and request authenticator are required")
        if self.task_plan_config is not None and not isinstance(
            self.task_plan_config, TaskPlanConfig
        ):
            raise TypeError("task plan configuration must be trusted TaskPlanConfig")

    async def evaluate_task_plan(
        self, caller: RequestCaller, question_id: str, proposal: Mapping[str, Any]
    ) -> Mapping[str, Any]:
        """Shared backend evaluation; durable execution admission is separate."""
        if self.task_plan_config is None:
            raise OperationRefused("UNAVAILABLE", {"capability": "task_plan"})
        return await evaluate_task_plan(
            self.services, self.task_plan_config, caller, question_id, proposal
        )

    def configure_acp(
        self, app: Any, *, trusted_roots: frozenset[str] | None = None
    ) -> None:
        """Opt in to the central ACP projection with explicit client roots.

        Without ``trusted_roots`` the host's ``ACP_TRUSTED_ROOTS`` setting
        supplies them (ARBORA-ACP-R001.5).

        This uses this invocation's existing authentication, operation policies
        and task owner. It does not register a second execution runtime.
        """
        from arbora.acp.central_runtime import configure_central_acp
        from arbora.acp.coding_session import trusted_roots_from_config

        if trusted_roots is None:
            trusted_roots = trusted_roots_from_config()
        configure_central_acp(app, self, trusted_roots=trusted_roots)

    def serve_acp(self, app: Any) -> None:
        """Compose the door for coding sessions, or say why there is none.

        Without the native owner of runs the route stays closed, with its reason in the
        log (ARBORA-ACP-R001.11.10).
        """
        try:
            self.configure_acp(app)
        except RuntimeError as missing:
            logger.warning("no door for coding sessions: %s", missing)

    def mount_acp_on_mcp(self, mcp: Any, host: Any, *, prefix: str = "/api") -> None:
        """Serve the coding sessions beside the MCP endpoint, on the same listener."""
        from starlette.applications import Starlette
        from starlette.routing import Mount

        from arbora.acp.http_transport import register_acp_routes
        from arbora.security.request_identity import ActorIdentityMiddleware

        app = Starlette()
        app.state.host = host
        # The routes of this listener have no identity of their own: the door reads its
        # caller like the web application does.
        app.add_middleware(
            ActorIdentityMiddleware,
            keys=host.caches.jwks,
            ingress=host.policy.ingress,
        )
        register_acp_routes(app, prefix="")
        self.serve_acp(app)
        path = (prefix.rstrip("/") or "/api") + "/acp"
        mcp._additional_http_routes.append(Mount(path, app=app))
        _live_and_end_together(mcp, app)

    def http_application(self) -> Any:
        """The operation-invoke API application over these shared services."""
        from arbora.api.http.app import create_api_application

        return create_api_application(
            services=self.services,
            visibility=self.services.policy_gate.check_op,
            authenticator=self.authenticator,
            invoke=invoke,
            scim_ports=self.scim_ports,
            config=self.services.config,
        )

    def run_compatibility_application(self) -> Any:
        from arbora.api.http.app import create_run_compatibility_application

        return create_run_compatibility_application(
            services=self.services, authenticator=self.authenticator, invoke=invoke
        )

    def mount_http(self, app: Any, *, prefix: str) -> None:
        from arbora.api.http.resource_metadata import protected_resource_metadata_route

        operations = self.http_application()
        app.mount((prefix.rstrip("/") or "/api") + "/v1", operations)
        app.router.routes.append(_provider_return(operations.state.console_page))
        app.mount(
            (prefix.rstrip("/") or "/api") + "/runs",
            self.run_compatibility_application(),
        )
        # The door publishes the operation API's protected-resource metadata
        # beside the operation API mount (ARBORA-IDENTITY-R030.3.1).
        app.router.routes.append(
            protected_resource_metadata_route(
                config=self.services.config,
                registry_digest=self.services.registry.digest,
            )
        )

    def mount_on_mcp(self, mcp: Any, *, prefix: str = "/api") -> None:
        """Serve the API beside the MCP endpoint of the served HTTP transport.

        FastMCP builds its HTTP application at run time from the server's
        additional routes; the API is one more mounted route there. Each API
        request authenticates its own bearer through ``authenticator``.
        """
        from starlette.routing import Mount

        from arbora.api.http.resource_metadata import protected_resource_metadata_route

        path = (prefix.rstrip("/") or "/api") + "/v1"
        mcp._additional_http_routes.append(Mount(path, app=self.http_application()))
        mcp._additional_http_routes.append(
            Mount(
                (prefix.rstrip("/") or "/api") + "/runs",
                app=self.run_compatibility_application(),
            )
        )
        # The served door publishes the operation API's protected-resource
        # metadata beside the operation API mount (ARBORA-IDENTITY-R030.3.1).
        mcp._additional_http_routes.append(
            protected_resource_metadata_route(
                config=self.services.config,
                registry_digest=self.services.registry.digest,
            )
        )
