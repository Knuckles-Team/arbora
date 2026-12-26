"""Serve overstory inside the arbora process as a supervised co-service.

CONCEPT:MERISTEM-OS.deployment.webui-co-service — overstory as a arbora co-service

Why this exists
---------------
Every piece of this was already built and only the last wire was missing:

* ``arbora[overstory]`` already declares ``overstory`` as an optional
  dependency, so the package is installable alongside arbora with no new
  distribution work.
* Arbora owns the gateway routers the dashboard fronts and injects them through
  overstory's public application-composer seam, so the frontend has no
  reverse dependency on Arbora and no duplicate route implementation.
* ``ENABLE_WEB_UI`` is already real config, and
  :func:`arbora.mcp_server.composition.detect_composition` already
  reports it as part of the composition plan.

What was missing is the branch that actually starts it. That branch previously
declined on the premise that overstory is "a separate Node/Vite frontend,
not a Python asyncio task". That premise is stale: overstory ships a FastAPI
application factory and *serves* its built Vite bundle as SPA static files, so
it runs in-process like any other ASGI app.

The identity consequence is the point
-------------------------------------
A co-service runs on ``_authorized_background_thread``, inheriting the arbora
process's verified actor and ``GraphSession`` for its whole lifetime. arbora
is the principal the engine's signer registry already trusts, so a WebUI
request handled here can sign engine admission **as itself**
(the engine's admission authority, MEDULLA-IDENTITY-R706)
— which is the only pairing the engine accepts
(``verify_register_identity_signature`` requires ``signer == principal``). Run
as a separate deployment, overstory holds no signer entry at all, which is
why tenant admission failed for every sign-in.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Mapping
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
from functools import partial
from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from arbora.access.action_policy import ActionPolicies
    from arbora.browser_control.browser_state import BrowserState
    from arbora.observability.state import Telemetry
from arbora.core.environment import default_env, read_env
from arbora.security.local_access import DEFAULT_WEB_UI_PORT, WEB_UI_PORT_ENV
from arbora.webui_host.connect_shell import ConnectShell

__all__ = [
    "WebParts",
    "build_web_application",
    "compose_web_application",
    "run_web_ui",
]

logger = logging.getLogger(__name__)

#: How often the serving loop checks the supervisor's stop event. Short enough
#: that shutdown is prompt, long enough that an idle co-service costs nothing.
_STOP_POLL_SECONDS = 0.5

#: Port the dashboard binds inside the arbora process. It MUST NOT be
#: ``config.port``: that is arbora's OWN listener (the MCP transport), so
#: reusing it makes the two co-services fight for one socket and whichever
#: loses crash-loops. A dedicated variable keeps them independent.
DEFAULT_WEB_UI_HOST = "127.0.0.1"

#: overstory refuses a non-loopback listener until the raw-query logging
#: decision is explicit. Mirrors ``overstory.server._ACCESS_LOG_POLICY_ENV``.
ACCESS_LOG_POLICY_ENV = "OVERSTORY_ACCESS_LOG_POLICY"


def compose_web_application(app: Any, host: Any) -> None:
    """Mount Arbora-owned REST routes into an Overstory application.

    Overstory owns browser/session presentation while Arbora owns the
    gateway routes it exposes. The WebUI factory invokes this composer before
    installing its SPA catch-all and security middleware, so Arbora does not
    import or modify WebUI internals and WebUI has no reverse dependency on
    Arbora.
    """

    from arbora.gateway.graph_api import register_graph_routes

    register_graph_routes(app, host)


def _local_page(port: int) -> AbstractContextManager[None]:
    """Without sign-in the page's listener takes the same codes and sessions."""
    from arbora.security import anonymous

    if not anonymous.enabled():
        return nullcontext()
    return anonymous.page_served(port, full=True)


async def _serve_until_stopped(
    server: Any,
    stop_event: threading.Event,
    browser_control_service: Any,
    browser: BrowserState,
) -> None:
    import asyncio

    if browser_control_service is not None:
        browser.register(browser_control_service)
        browser.bind_owner(browser_control_service)
    task = asyncio.ensure_future(server.serve())
    try:
        while not stop_event.is_set() and not task.done():
            await asyncio.sleep(_STOP_POLL_SECONDS)
    finally:
        server.should_exit = True
        try:
            await task
        finally:
            if browser_control_service is not None:
                browser.unregister(browser_control_service)


@dataclass(frozen=True)
class WebParts:
    """What the web interface needs of the arbora that serves it."""

    action_policies: ActionPolicies
    engine: Any
    verbs: Mapping[str, Any]
    mcp_delegation: Mapping[str, Any]
    browser: BrowserState
    telemetry: Telemetry
    host_context: Any
    session_boundary: Any = None


def build_web_application(
    parts: WebParts, bind_host: str, bind_port: int, auth_mode: str
) -> tuple[Any, Any]:
    """The packaged web interface, and its browser control where it has one."""
    # Import here, not at module import: arbora must start normally when the
    # `ag-ui` extra is absent, and only a deployment that asked for the WebUI
    # should ever pay this import.
    from overstory.api_extensions import (
        get_engine_bounded,
        invoke_governed_helper,
    )
    from overstory.browser_control import revalidate_browser_control_session
    from overstory.orchestrator_model import build_orchestrator_model
    from overstory.server import create_agent_web_app

    # Assemble exactly what overstory's own entrypoint assembles.
    #
    # NOT `server.app.build_agent_app`: that constructs au's ENTIRE server
    # application -- skills, ontology, A2A, embedding writes -- and mounts the
    # dashboard as one part of it. Measured in the live pod, that path had not
    # finished building after 32 minutes against a contended engine (16s
    # commits), so the listener never bound and the co-service looked hung. The
    # dashboard is a frontend facade over routes composed below; it needs the
    # orchestrator-model agent and the delegation helpers, nothing more. Same
    # measurement, this path: 11 seconds to a built app.
    from pydantic_ai import Agent

    from arbora.browser_control.browser_control_service import (
        browser_control_factory_kwargs,
    )
    from arbora.webui_host.contact_governance import (
        contact_delivery_factory_kwargs,
    )
    from arbora.webui_host.voice_delegation import (
        webui_voice_delegation_helpers,
    )

    agent = Agent(build_orchestrator_model(get_engine_bounded))
    helpers = {
        **parts.mcp_delegation,
        **webui_voice_delegation_helpers(lambda: parts.engine, parts.verbs),
    }
    contact_kwargs = contact_delivery_factory_kwargs(
        create_agent_web_app,
        lambda operation: invoke_governed_helper(operation, deadline=10.0),
    )
    browser_control_kwargs = browser_control_factory_kwargs(
        create_agent_web_app,
        parts.engine,
        lambda operation: invoke_governed_helper(operation, deadline=10.0),
        browser=parts.browser,
        telemetry=parts.telemetry,
        action_policy=parts.action_policies.for_engine(parts.engine),
        session_revalidator=revalidate_browser_control_session,
    )
    from arbora.webui_host.person_answers import person_factory_kwargs
    from arbora.webui_host.session_boundary import identity_factory_kwargs

    identity_kwargs = identity_factory_kwargs(
        auth_mode,
        parts.session_boundary,
        factory=create_agent_web_app,
        listener_host=bind_host,
    )
    app = create_agent_web_app(
        agent,
        workspace_helpers=helpers,
        listener_host=bind_host,
        # The qualified EG boundary already owns /auth and /api/v1. Adding
        # legacy REST here installs a second app-wide bearer gate that blocks
        # the public sign-in shell. Other identity modes keep their composer.
        application_composer=None
        if identity_kwargs.get("auth_mode") == "eg"
        else partial(compose_web_application, host=parts.host_context),
        **identity_kwargs,
        **person_factory_kwargs(
            create_agent_web_app,
            auth_mode,
            parts.host_context.caches.jwks,
            port=bind_port,
        ),
        **contact_kwargs,
        **browser_control_kwargs,
    )

    return app, browser_control_kwargs.get("browser_control")


def _serve_web_ui(
    parts: WebParts, bind_host: str, bind_port: int, stop_event: threading.Event
) -> None:
    import asyncio

    import uvicorn

    mode = parts.host_context.config.webui_auth_mode
    app, browser_control_service = build_web_application(
        parts, bind_host, bind_port, mode
    )

    # Uvicorn access records include the raw query string, which can carry user
    # searches and graph symbols — same redaction posture as overstory's own
    # standalone entrypoint.
    server = uvicorn.Server(
        uvicorn.Config(
            ConnectShell(app), host=bind_host, port=bind_port, access_log=False
        )
    )
    # Signal handlers may only be installed from the main thread, and the
    # supervisor owns shutdown through ``stop_event`` regardless.
    cast(Any, server).install_signal_handlers = lambda: None

    logger.info(
        "overstory co-service serving in-process on %s:%s", bind_host, bind_port
    )
    asyncio.run(
        _serve_until_stopped(
            server,
            stop_event,
            browser_control_service,
            parts.browser,
        )
    )


def run_web_ui(
    stop_event: threading.Event,
    *,
    action_policies: ActionPolicies,
    engine: Any,
    verbs: Mapping[str, Any],
    mcp_delegation: Mapping[str, Any],
    browser: BrowserState,
    telemetry: Telemetry,
    host_context: Any,
    host: str | None = None,
    port: int | None = None,
    session_boundary: Any = None,
) -> None:
    """Serve the WebUI dashboard until ``stop_event`` is set.

    A blocking ``run(stop_event)`` callable in the shape
    :meth:`~arbora.mcp_server.composition.CoServiceSupervisor.start_service`
    expects, so the supervisor's bounded-restart policy applies unchanged.

    Raises:
        ImportError: if the ``ag-ui`` extra is not installed. Deliberately
            propagated rather than swallowed — a deployment that set
            ``ENABLE_WEB_UI`` asked for this, and silently serving nothing is
            the failure mode this whole change exists to remove.
    """

    config = host_context.config
    bind_host = host or str(getattr(config, "host", None) or DEFAULT_WEB_UI_HOST)
    if port:
        bind_port = int(port)
    else:
        raw = str(read_env(WEB_UI_PORT_ENV, "") or "").strip()
        try:
            bind_port = int(raw) if raw else DEFAULT_WEB_UI_PORT
        except ValueError:
            raise RuntimeError(
                f"{WEB_UI_PORT_ENV}={raw!r} is not an integer port"
            ) from None

    own_port = getattr(config, "port", None)
    if own_port is not None and int(own_port) == bind_port:
        # Fail loudly rather than crash-loop against arbora's own socket.
        raise RuntimeError(
            f"the dashboard cannot bind port {bind_port}: that is arbora's own "
            f"listener. Set {WEB_UI_PORT_ENV} to a free port."
        )

    # An embedder OWNS the ASGI server, so it must make the WebUI's raw-query
    # logging decision explicitly: a non-loopback listener refuses to start
    # without one (`_resolve_access_log_policy`). We pass `access_log=False` to
    # uvicorn below, so `disabled` is the declaration that matches what this
    # server actually does -- the same choice overstory's own entrypoint
    # makes. `setdefault`, so an operator may select `redacted` instead and
    # supply a redacting access logger.
    default_env(ACCESS_LOG_POLICY_ENV, "disabled")

    parts = WebParts(
        action_policies,
        engine,
        verbs,
        mcp_delegation,
        browser,
        telemetry,
        host_context,
        session_boundary,
    )
    with _local_page(bind_port):
        _serve_web_ui(parts, bind_host, bind_port, stop_event)
