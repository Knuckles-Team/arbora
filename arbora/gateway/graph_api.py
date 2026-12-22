"""Centralized Knowledge Graph REST surface for the API gateway.

CONCEPT:MERISTEM-ECO.mcp.knowledge-graph-exposure — Knowledge Graph API Gateway

The full Knowledge Graph REST API (``/graph/*``, ``/sessions``, ``/goals``,
``/tools``) is now owned by this gateway rather than the ``arbora`` MCP server,
which has been slimmed to a thin FastMCP wrapper (MCP tools only). Funnelling all
graph HTTP traffic through this single persistent process eliminates the
embedded-DB file-lock contention that arises when many clients
(agent-terminal-ui, geniusbot, subagents, ingestion scripts) each open the graph
store directly.

The canonical action route table is supplied through
:class:`arbora.gateway.ports.GatewayApplicationPort`, so this transport does
not import the application implementation. :func:`register_graph_routes` is
the single gateway composition entry point.
"""

from __future__ import annotations

import logging

from starlette.requests import Request
from starlette.responses import JSONResponse

from arbora.gateway.state import gateway_of

logger = logging.getLogger(__name__)

SQL_SCHEMA_PATH = "/graph/sql-schema"

SQL_SCHEMA_SUMMARY = "Introspect the engine SQL catalog (read-only, no caller SQL)"

SQL_SCHEMA_DESCRIPTION = (
    "Return the `catalogs -> tables/views -> columns` projection of the "
    "engine's synthesized, read-only `information_schema` -- the schema tree a "
    "catalog browser renders. Accepts an OPTIONAL JSON body "
    '`{"schema": "<name>"}`; it carries **no SQL**. Every statement issued is a '
    "server-authored constant "
    "(`arbora.mcp_server.backing.tools.graph_tools.CATALOG_STATEMENTS`) and the schema "
    "filter is validated as a SQL identifier and applied in Python, so there is "
    "no interpolation and no path to row data. Dispatches through the same "
    "`_execute_tool` action core as the MCP `graph_table` tool, under the "
    "caller's own GraphSession (`kg:read`) and the engine's row-level "
    "isolation. Fails closed: an unreadable catalog is a typed 4xx/5xx error, "
    "never an empty success. The response's `capabilities` block reports which "
    "facets the engine can actually answer (primary keys and nullability are "
    "currently not tracked engine-side)."
)


async def _sql_schema_endpoint(request: Request) -> JSONResponse:
    """Serve ``POST /graph/sql-schema`` — the read-only catalog projection."""
    from arbora.security.session import resolve_session

    try:
        resolve_session(required_scope="kg:read")
    except Exception as exc:  # authz failures are 403, never 500
        logger.info("sql-schema denied: %s", exc, exc_info=True)
        return JSONResponse(
            {
                "status": "error",
                "code": "forbidden",
                "message": "SQL catalog introspection denied",
            },
            status_code=403,
        )

    handler = gateway_of(request).sql_schema.get()
    if handler is None:
        return JSONResponse(
            {
                "status": "error",
                "code": "catalog_unavailable",
                "message": "SQL catalog introspection is not configured",
            },
            status_code=503,
        )
    status, payload = await handler(await _sql_schema_filter(request))
    return JSONResponse(payload, status_code=status)


async def _sql_schema_filter(request: Request) -> str | None:
    """The optional ``schema`` name from the request body (never SQL text)."""
    try:
        body = await request.json()
    except ValueError:  # an absent/blank body means "every schema"
        return None
    if not isinstance(body, dict):
        return None
    return body.get("schema")


def _mount_sql_schema_route(app, prefix: str = "/api") -> None:
    """Mount ``{prefix}/graph/sql-schema``.

    Registered with FastAPI's ``add_api_route`` (not raw ``add_route``) so the
    route is visible in the generated OpenAPI spec -- ``scripts/
    check_openapi_coverage.py`` ratchets on undocumented raw-Starlette routes,
    and a new one would be a regression.
    """
    path = f"{prefix}{SQL_SCHEMA_PATH}"
    if any(getattr(r, "path", None) == path for r in getattr(app, "routes", [])):
        return
    if hasattr(app, "add_api_route"):  # FastAPI
        app.add_api_route(
            path,
            _sql_schema_endpoint,
            methods=["POST"],
            name="graph_sql_schema",
            summary=SQL_SCHEMA_SUMMARY,
            description=SQL_SCHEMA_DESCRIPTION,
        )
    else:  # plain Starlette
        app.add_route(path, _sql_schema_endpoint, methods=["POST"])
    logger.info("Mounted read-only SQL catalog introspection at %s", path)


def register_graph_routes(app, host, prefix: str = "/api") -> None:
    """Mount the centralized Knowledge Graph REST surface onto ``app``.

    Args:
        app: The FastAPI/Starlette application to mount routes on.
        host: The host context the routes read; set once as ``app.state.host``.
        prefix: Path prefix for every route (default ``/api`` → e.g.
            ``/api/graph/query``, ``/api/sessions``).

    Registers all KG tools so handlers dispatch through the host tool table.
    Graph queries use the typed ``/api/graph/query`` action surface; there is no
    second raw query route.
    """
    app.state.host = host

    # Populate the host tool table without starting the MCP server's own engine
    # bootstrap — the gateway owns the engine/daemon lifecycle.
    application = host.gateway.application()
    application.ensure_tools_registered()

    # Per-tenant token-bucket rate limiting
    # (CONCEPT:MERISTEM-OS.observability.no-op-without-metrics). Added BEFORE
    # the identity middleware so it sits INSIDE it (Starlette: last added =
    # outermost) — the server-minted ActorContext is already in scope when
    # the bucket key (tenant → actor → client IP) is resolved. Disabled by
    # default (GATEWAY_RATE_LIMIT=0); /metrics and health paths are exempt.
    if host.config.gateway_rate_limit > 0:
        from arbora.api.domain.gateway.rate_limit import GatewayRateLimitMiddleware

        app.add_middleware(GatewayRateLimitMiddleware, config=host.config)

    # Server-minted JWT identity
    # (CONCEPT:MERISTEM-OS.identity.authenticated-identity-enforcement).
    # Validates ``Authorization: Bearer`` via
    # the existing JWKS machinery, scopes the request to an authenticated
    # ActorContext + GraphSession, and rejects unauthenticated requests with 401.
    from arbora.security.request_identity import ActorIdentityMiddleware

    app.add_middleware(
        ActorIdentityMiddleware,
        keys=host.caches.jwks,
        ingress=host.policy.ingress,
        public_pages=True,
    )

    # Every request reports its failures to this host's error store.
    from arbora.gateway.errors_scope import ErrorsScopeMiddleware

    app.add_middleware(ErrorsScopeMiddleware, errors=host.observability.errors)

    # Python-tier Prometheus metrics
    # (CONCEPT:MERISTEM-OS.observability.no-op-without-metrics). Added LAST so the
    # metrics middleware is OUTERMOST — auth rejections (401) and rate-limit
    # rejections (429) are counted too. GET /metrics remains behind the
    # identity middleware when KG authentication is required. Both the gateway and
    # the overstory backend mount through here, so both get the same
    # instrumentation. With prometheus_client absent (optional ``metrics``
    # extra) everything degrades to a no-op.
    if host.config.gateway_metrics:
        from arbora.observability.gateway_metrics import (
            GatewayMetricsMiddleware,
            metrics_endpoint,
        )

        app.add_middleware(
            GatewayMetricsMiddleware, trend=host.observability.signals.gateway
        )
        if not any(getattr(r, "path", None) == "/metrics" for r in app.routes):
            if hasattr(app, "add_api_route"):  # FastAPI
                app.add_api_route(
                    "/metrics",
                    metrics_endpoint,
                    methods=["GET"],
                    include_in_schema=False,
                )
            else:  # plain Starlette
                app.add_route("/metrics", metrics_endpoint, methods=["GET"])

    application.mount_rest_routes(app, prefix=prefix)

    # Read-only SQL catalog introspection (CONCEPT:MERISTEM-KG.query.raw-python) — the
    # catalogs → tables/views → columns projection the overstory catalog
    # browser renders. Deliberately NOT a raw SQL passthrough: it takes no query
    # text, only an optional identifier-validated schema filter, and dispatches
    # through the same ``_execute_tool`` action core as the MCP ``graph_table``
    # tool. See arbora/mcp_server/backing/tools/graph_tools/py.
    _mount_sql_schema_route(app, prefix=prefix)

    # Native swarm supervisory plane (CONCEPT:MERISTEM-OS.safety.ontological-guardrail):
    # /fleet/* + approvals.
    from arbora.gateway.fleet import mount_fleet_routes

    mount_fleet_routes(app, prefix=prefix)

    # Granular, typed, OpenAPI-visible ontology/object reads layered on top of
    # the collapsed action-routed twins (resource-style GET-by-id + history).
    from arbora.gateway.ontology_api import register_ontology_routes

    register_ontology_routes(app, prefix=prefix)

    # Schema-context query surface (ARBORA-DATA-MARKET-R005, GDM-03) — same
    # owning service a future MCP graph_schema action will share (SC-05).
    from arbora.gateway.schema_context_api import register_schema_context_routes

    register_schema_context_routes(app, prefix=prefix)

    # Clean-break browser projection over the same typed authorities: current
    # AgentComponent entries plus Arbora workflow/agent catalogs. WebUI owns
    # no fallback routes or filesystem discovery.
    from arbora.gateway.enhanced_catalog_api import (
        register_enhanced_catalog_routes,
    )

    register_enhanced_catalog_routes(app, prefix=prefix)

    # Browser OAuth callbacks are part of the same authenticated gateway
    # surface; pass the graph prefix explicitly so providers register the
    # exact deployed callback path without accidental double-prefixing.
    from arbora.gateway.remote_oauth_api import register_remote_oauth_routes

    register_remote_oauth_routes(app, prefix=prefix)

    # Service dashboard REST reads and the /ws/dashboard stream
    # (ARBORA-HOST-R019). overstory composes these from Arbora.
    from arbora.gateway.dashboard_api import register_dashboard_routes

    register_dashboard_routes(app, prefix=prefix)

    # Streams: committed graph changes (R062.2) and meeting transcripts (R065.2).
    from arbora.gateway.graph_changes_ws import register_graph_change_routes
    from arbora.gateway.meetings_ws import register_meeting_routes

    register_graph_change_routes(app)
    register_meeting_routes(app)

    from arbora.acp.http_transport import register_acp_routes

    register_acp_routes(app, prefix=prefix)

    from arbora.messaging.webhook_ingress import register_inbound_route

    register_inbound_route(app, prefix=prefix)

    logger.info(
        "Mounted centralized Knowledge Graph REST routes + fleet supervisory "
        "plane under %r (arbora MCP is now a thin wrapper).",
        prefix,
    )
