"""Serving lifecycle for the native arbora MCP application."""

from __future__ import annotations

import asyncio
import logging
import sys
from collections.abc import Callable
from functools import partial
from pathlib import Path
from typing import Any

from scion_sdk.mcp.network import build_network_serving_config

from arbora.access.action_policy import ActionPolicies
from arbora.api.domain.fleet.account_contract import CONNECTED_ACCOUNTS
from arbora.browser_control.browser_state import BrowserState
from arbora.content import register_installed_content
from arbora.core.engine_loop import ENGINE_LOOP
from arbora.core.environment import read_env, write_env
from arbora.core.settings import RuntimeConfig
from arbora.fleet.connected_accounts import ConnectedAccounts
from arbora.fleet.state import FleetState
from arbora.identity.ports import BrowserBoundaryFactory, IdentityLifecycle
from arbora.mcp_server import runtime
from arbora.mcp_server.composition import (
    install_gateway_application,
    served_engine_address,
    start_composed_services,
)
from arbora.mcp_server.host_caches import ToolTable, WarmupSlot
from arbora.mcp_server.host_context import (
    HostContext,
    bind_a2a_decision,
    bind_invocation_probes,
    bind_metric_evidence,
    bind_ranking,
    bind_signed_ingress,
)
from arbora.mcp_server.hosted_invocation import HostedInvocation
from arbora.observability.boot_phases import boot_mark
from arbora.observability.state import Telemetry
from arbora.security.key_cache import JwksCache
from arbora.security.process_authority import ProcessAuthority
from arbora.semantic_content import default_content_providers

logger = logging.getLogger(__name__)

#: How long arbora's own packs wait for the first connectors.
CONNECTORS_FIRST_S = 30.0


def _chats_of(host: Any, invocation: Any) -> tuple[Any, ...]:
    """The chats of people as a background service; none without operations to serve."""
    if invocation is None:
        return ()
    from arbora.mcp_server.chat_door import chat_host

    found = chat_host(
        invocation.services,
        host.config,
        host.engine.served,
        host.authority.door_session,
    )
    return (found,)


def _changeset_seams(invocation: Any) -> Any:
    """The run ports' changeset seams, only when the host has the engine to stage through."""
    send = getattr(invocation, "engine_send", None)
    if invocation is None or send is None:
        return None
    from arbora.agent_host.changeset_seams import production_changeset_seams
    from arbora.agent_host.host_port_composition import run_of, run_principal_call

    return production_changeset_seams(
        run_principal_call(invocation.services), send, run_of
    )


def _register_semantic_content(mcp: Any, probes: Any) -> Any:
    """Expose independently owned semantic artifacts through the SDK contract.

    The content loads once arbora serves (ARBORA-HOST-R051.2); requests for it wait.

    ConnectorPack capture consumes these MCP resources and EG ``AttachPack``
    remains the sole authority that interprets/activates their SHACL content.
    Arbora deliberately performs no local shape parsing or attachment.
    """

    from arbora.mcp_server.content_start import HEALTH_PROBE, ContentStart

    def build(target: Any) -> None:
        register_installed_content(target, default_content_providers())

    content = ContentStart(mcp, build).attach()
    probes.bind(HEALTH_PROBE, content.probe)
    return content


def _configure_arbora_otel(telemetry: Telemetry) -> None:
    """Activate the canonical metadata-only OTLP pipeline when configured."""

    if not read_env("ENABLE_OTEL"):
        return
    try:
        from arbora.observability.custom_observability import setup_otel

        setup_otel(telemetry, service_name="arbora")
    except Exception as exc:  # observability cannot prevent serving
        logger.warning(
            "Arbora OTLP setup failed; trace export is disabled: %s",
            exc,
            exc_info=True,
        )


def _configure_telemetry_engine_otel(telemetry: Telemetry) -> None:
    """Eagerly start the standard-env-var OTLP trace pipeline (X2).

    CONCEPT:MERISTEM-OS.observability.telemetry-observability — independent of
    ``_configure_arbora_otel``'s ``ENABLE_OTEL``-gated Logfire/Langfuse
    pipeline: :func:`~arbora.observability.telemetry.configure_standard_otel`
    self-gates purely on the standard ``OTEL_EXPORTER_OTLP_ENDPOINT``/``OTEL_SERVICE_NAME``/
    ``OTEL_TRACES_EXPORTER`` vars (falling back to ``MEDULLA_OBS_ADDR``),
    so no new env var is introduced here. This is the ONE process-bootstrap
    call site that activates it for the arbora MCP server — never per-request.
    """
    try:
        from arbora.observability.telemetry import configure_standard_otel

        configured = configure_standard_otel(telemetry, service_name="arbora")
        logger.info(
            "Arbora OTLP trace export (standard env vars): %s",
            "enabled" if configured else "disabled",
        )
    except Exception as exc:  # observability cannot prevent serving
        logger.warning(
            "Arbora TelemetryEngine OTel setup failed: %s",
            exc,
            exc_info=True,
        )


def _preflight_mcp_sdk_floor() -> None:
    """Fail startup loudly when the MCP SDK or scion-sdk is below the declared floor.

    CONCEPT:MERISTEM-ECO.mcp.protocol-compat-bridge — closes D-OB-18.

    The category defect this exists for is that source-vs-installed divergence was
    INVISIBLE: arbora source targeting fastmcp 4 / mcp 2 ran for weeks on an image
    that shipped fastmcp 3.4.5 / mcp 1.29.0, and the only symptom was a single ERROR
    log line as `attach_fleet_loader` lost every fleet meta-tool to
    ``ImportError: cannot import name 'MCPError'``. A rebuilt image with no assertion
    just resets that clock, so the assertion runs here, at startup, as well as at
    image-build time.

    Enforcement is a hook, not a hardcoded policy: ``MCP_SDK_FLOOR_ENFORCE`` selects
    ``error`` (default — refuse to start, because a arbora that silently loses its
    fleet surface is worse than one that will not come up) or ``warn`` (log and
    continue, for an operator who is knowingly running a mismatched pair during a
    migration).
    """
    from arbora.fleet.protocol_compat import check_mcp_sdk_floor

    result = check_mcp_sdk_floor()
    if result["ok"] is True:
        logger.info("MCP SDK floor OK: %s", result["detail"])
        return
    if result["ok"] is None:
        logger.warning("MCP SDK floor check skipped: %s", result["detail"])
        return

    mode = str(read_env("MCP_SDK_FLOOR_ENFORCE") or "error").strip().lower()
    message = (
        f"an installed SDK is not a version this arbora works with: {result['detail']}. "
        "The runtime image and this source tree have diverged — rebuild the image "
        "(docker/arbora-unified.Dockerfile) so its dependency closure matches the "
        "source it serves. Set MCP_SDK_FLOOR_ENFORCE=warn to start anyway."
    )
    if mode == "warn":
        logger.error("arbora starting with a mismatched MCP SDK: %s", message)
        return
    raise RuntimeError(message)


def _attach_fleet_runtime(
    mcp: Any,
    fleet_catalog_reader: Any,
    fleet: FleetState,
    authority: ProcessAuthority,
) -> Any:
    """Attach the mandatory fleet surface or fail before serving."""

    try:
        from arbora.fleet.fleet_loader import attach_fleet_loader

        return attach_fleet_loader(
            mcp,
            catalog_reader=fleet_catalog_reader,
            fleet=fleet,
            authority_scope=partial(runtime.verified_tool_session_scope, authority),
            signer=authority.signer,
        )
    except Exception as exc:
        raise RuntimeError(
            "arbora fleet loader attach failed: the intent tools could not be "
            "bound to the MCP fleet (find/act/manage fleet operations), so the "
            "served surface would silently lose fleet access."
        ) from exc


def _with_browser(
    factory: Callable[..., Any] | None,
    browser: BrowserState,
    keys: JwksCache,
    settings: RuntimeConfig,
    broker: Any,
) -> BrowserBoundaryFactory | None:
    """The boundary factory handed the host's browser state, keys, settings and broker."""
    if factory is None:
        return None
    return partial(
        factory, browser=browser, keys=keys, settings=settings, broker=broker
    )


def _served_invocation(
    *,
    host: HostContext,
    browser_boundary_factory: BrowserBoundaryFactory | None = None,
) -> tuple[HostedInvocation, Any]:
    """Compose the operation-invoke API, the one surface of a served process.

    The process authority is minted first because the invoke runtime's service
    principal and scopes are that authority's. The engine is the configured one
    or the one this host starts itself; the surface is the same (ARBORA-HOST-R047).
    """
    from arbora.a2a.source_grant import EngineSourceGrants
    from arbora.agent_host.ecosystem_guide import EcosystemGuide, LateUseCases
    from arbora.api.domain.ingest.source_readers import SourceReaders
    from arbora.fleet.server_registry import packages_of
    from arbora.mcp_server.backing.server_parser import create_mcp_parser
    from arbora.mcp_server.current_plan_reader import NativeCurrentPlanReader
    from arbora.mcp_server.fleet_composition import LateFleetGateway, LateServerAdmin
    from arbora.mcp_server.run_reader import NativeRunReader
    from arbora.mcp_server.served_invocation import served_invocation_from_settings
    from arbora.mcp_server.source_reader import NativeSourceReader
    from arbora.mcp_server.task_plan import configured_task_plan
    from arbora.modality.fleet_port import NativeIntentFleet
    from arbora.usecase.running import offered_builtin_agents
    from arbora.workflow_worker import WorkflowRunStarter

    # A wrong task-plan setting is refused before any authority is minted.
    configured_task_plan(host.config)
    args, _unknown = create_mcp_parser().parse_known_args()
    session = runtime._mint_process_session(
        str(getattr(args, "transport", "stdio")), host.caches.jwks, host.config
    )
    from arbora.a2a.own_sessions import OwnSessions
    from arbora.browser_control.browser_control_runtime import (
        dispatch_browser_operation,
    )

    fleet = LateFleetGateway()
    own_sessions = OwnSessions(host.runs.a2a)
    use_cases = LateUseCases()
    invocation = served_invocation_from_settings(
        config=host.config,
        keys=host.caches.jwks,
        process_session=lambda: session,
        engine_pool=host.engine.pool,
        action_policies=host.policy.action_policies,
        bindings={
            "a2a": host.runs.a2a,
            "own_sessions": own_sessions,
            "identity_broker": host.runs.identity_broker,
            "engine": host.engine.served,
            "run_origins": host.runs.origins,
            "run_ports": host.runs.ports,
            "health": host.observability.health,
            "config": host.config,
            "fleet_gateway": fleet,
            "use_cases": use_cases,
            "ecosystem_guide": EcosystemGuide(
                use_cases=use_cases,
                offered_agents=partial(offered_builtin_agents, host.fleet.declarations),
                packages_of=packages_of,
            ),
            "source_readers": SourceReaders(),
            "server_admin": LateServerAdmin(),
            CONNECTED_ACCOUNTS: ConnectedAccounts(host.fleet.oauth_brokers),
            "intent_verbs": host.caches.tools.verbs,
            "workflow_worker": WorkflowRunStarter(
                host.engine.served,
                NativeIntentFleet(host.caches.tools.verbs),
                worker_ref="arbora-workflow",
            ),
            "fleet_virtual_catalog": host.fleet.virtual_catalog,
            "fleet_declarations": host.fleet.declarations,
            "fleet_ranking": host.fleet.ranking,
            "tool_declarations": host.fleet.declarations,
            "browser_control": partial(dispatch_browser_operation, host.browser),
            "current_plan_reader": NativeCurrentPlanReader(),
            "source_reader": NativeSourceReader(),
            "source_grants": EngineSourceGrants(host.config.source_run_branch),
            "run_trace_reader": NativeRunReader(
                host.engine.served, origins=host.runs.origins, config=host.config
            ),
        },
        fleet_effect=fleet.effect,
        browser_boundary_factory=_with_browser(
            browser_boundary_factory,
            host.browser,
            host.caches.jwks,
            host.config,
            host.runs.identity_broker,
        ),
    )
    own_sessions.held = invocation.session_holders
    host.browser.bypass = getattr(invocation.services.approvals, "bypass", None)
    return invocation, session


def bind_credential_authority(fleet_mux: Any, invocation: Any) -> None:
    """Give the multiplexer's child call path the host's credential authority (R893)."""
    send = getattr(invocation, "engine_send", None)
    if send is None or fleet_mux is None:
        return
    import time

    from arbora.gateway.credential_engine import engine_authority

    fleet_mux.credential_authority = engine_authority(
        send, lambda: time.time_ns() // 1_000_000
    )


def _bind_source_readers(readers: Any, fleet_mux: Any) -> None:
    """Let the sync read who owns a server from the running fleet (ARBORA-OPS-R020.6.10)."""
    if readers is not None:
        from arbora.fleet.source_access import bind_source_readers

        bind_source_readers(readers, fleet_mux)


def _bind_accounts(accounts: ConnectedAccounts | None, fleet_mux: Any) -> None:
    if accounts is not None:
        accounts.bind(fleet_mux.load_catalog)


def _bind_served_fleet(
    invocation: HostedInvocation | None, fleet_mux: Any, reader: Any
) -> None:
    """Bind the governed fleet gateway once the multiplexer is attached."""
    if invocation is None:
        return
    from arbora.mcp_server.fleet_composition import (
        LateFleetGateway,
        bind_fleet_gateway,
    )

    bind_credential_authority(fleet_mux, invocation)
    bound = getattr(invocation.services.runtime, "bindings", {})
    _bind_source_readers(bound.get("source_readers"), fleet_mux)
    _bind_accounts(bound.get(CONNECTED_ACCOUNTS), fleet_mux)
    late = bound.get("fleet_gateway")
    if isinstance(late, LateFleetGateway):
        bind_fleet_gateway(
            late,
            mux=fleet_mux,
            reader=reader,
            services=invocation.services,
            engine_send=invocation.engine_send,
            feature_schema=invocation.decision_feature_schema,
            principal=invocation.decision_principal,
        )


def _register_resident_surface(
    mcp: Any, fleet_mux: Any, invocation: HostedInvocation | None, tools: ToolTable
) -> Any:
    """Attach the six verbs and four fleet tools once (ARBORA-OPS-R035.2).

    Returns the door content service that lists the admitted connectors'
    prompts and resources (ARBORA-FLEET-R102), or None when nothing is bound.

    Runs after the multiplexer is attached and the fleet gateway is bound, so
    the live authorities exist. A failure aborts startup: a host that served
    a surface without them would silently lose the governed fleet.
    """
    if invocation is None:
        return None
    from arbora.mcp_server.fleet_composition import LateFleetGateway, session_key
    from arbora.mcp_server.registration import FleetMCPBinding, register_mcp_tools

    late = getattr(invocation.services.runtime, "bindings", {}).get("fleet_gateway")
    projection = tools.projection
    if not isinstance(late, LateFleetGateway) or late.ops is None or projection is None:
        raise RuntimeError(
            "the resident MCP surface needs the bound fleet gateway and the "
            "served operation projection"
        )
    binding = FleetMCPBinding(projection, late.ops, session_key)
    return asyncio.run(register_mcp_tools(mcp, fleet_mux, binding))


def _bind_usecase_prompts(mcp: Any, fleet_mux: Any, declarations: Any) -> Any:
    """Serve the bundled use-case catalogue as prompts (ARBORA-FLEET-R099).

    The catalogue data is bundled at build time from its pinned version
    (ARBORA-FLEET-R099.5, ``scripts/bundle_usecase_catalogue.py``); a source
    tree that has not run the bundler serves no use-case prompts and says so
    by name (the ARBORA-FLEET-R044.3 pattern). A bundle that is present but
    fails the provider's schema is a packaging fault and aborts startup (the
    ARBORA-FLEET-R044.2 pattern: malformed is an error). The controller's
    admitted set is the engine-admitted connectors of the multiplexer's catalog
    read, never a server that is merely registered (ARBORA-FLEET-R099.3, R127).
    """
    from arbora.usecase.catalogue import bundle_path, load_usecase_catalogue
    from arbora.usecase.prompts import serve_builtin_agents

    bundle = bundle_path()
    if not bundle.is_file():
        logger.info(
            "no bundled use-case catalogue at %s; no use-case prompts are served "
            "(run scripts/bundle_usecase_catalogue.py to build one)",
            bundle,
        )
        return None
    try:
        catalogue = load_usecase_catalogue(bundle)
    except Exception as exc:
        raise RuntimeError(f"the bundled use-case catalogue is invalid: {exc}") from exc
    from arbora.fleet.server_registry import by_package, packages_of
    from arbora.usecase.running import offered_builtin_agents, running_versions

    return serve_builtin_agents(
        mcp,
        catalogue,
        # A case names a package, and a server can have another name.
        lambda: packages_of(fleet_mux.admitted_connectors()),
        lambda: by_package(running_versions(fleet_mux)),
        lambda: offered_builtin_agents(declarations),
    )


def _tell_use_cases(invocation: Any, usecase_prompts: Any) -> None:
    """Let the ecosystem operations read the use cases that this door serves (R170)."""
    if usecase_prompts is not None and invocation is not None:
        served = invocation.services.runtime.bindings["use_cases"]
        served.bind(usecase_prompts.served_cases)


def _after_pass(mcp: Any, usecase_prompts: Any, door: Any, *others: Any) -> Any:
    """The onboarding pass's listener: the use-case prompts, then the door lists.

    ARBORA-FLEET-R099.3 and R102: every successful pass re-evaluates the
    use-case prompts and announces a changed set of admitted connector content.
    Then the cases that can run are stored as workflows (R099.6).
    """
    listeners = []
    if usecase_prompts is not None:
        if door is not None:
            usecase_prompts.use_ledger(door.ledger)
        listeners.append(usecase_prompts.refresh_and_notify)
    if door is not None:
        listeners.append(lambda: door.refresh_and_notify(mcp))
    listeners.extend(filter(None, others))
    if not listeners:
        return None

    async def after_pass() -> None:
        for listener in listeners:
            await listener()

    return after_pass


async def _connectors_first(fleet: Any) -> None:
    """Leave the engine to the first connectors, but not for ever (ARBORA-FLEET-R078)."""
    await asyncio.to_thread(fleet.connectors_imported.wait, CONNECTORS_FIRST_S)


def _start_catalog_warmup(
    slot: WarmupSlot,
    engine: Any,
    session: Any,
    reader: Any,
    fleet_mux: Any,
    action_policies: ActionPolicies,
    authority: ProcessAuthority,
    gateway: Any,
    feature_schema: Any = None,
    after_pass: Any = None,
    *,
    served_url: str,
    engine_address: str = "",
    fleet_start: Any,
) -> Any:
    """Compose the catalog authorities and onboard the fleet beside it, off boot.

    ``feature_schema`` is the served invocation's verified-pin lookup; the
    definition admission reads it at boot.

    Both run under the process session on the warm-up thread, which does not
    inherit the boot thread's context (ARBORA-FLEET-R078).
    """
    from arbora.mcp_server.catalog_composition import (
        compose_catalog_authorities,
        install_catalog_authorities,
    )
    from arbora.mcp_server.catalog_warmup import start_catalog_warmup
    from arbora.mcp_server.local_content import provision_local_content
    from arbora.security.actor_context import use_actor
    from arbora.security.session import use_session

    async def compose() -> None:
        from arbora.epistemic import temporary_client_scope

        # The warm-up loop runs beside the serving loop. Its engine
        # transports are scoped to it, so they never claim the serving loop's
        # pool clients (the onboarding thread does the same, R041.18).
        with use_actor(session.actor), use_session(session):
            async with temporary_client_scope():
                from arbora.mcp_server.own_packs import import_missing_own_packs

                authorities = {
                    "gateway": gateway,
                    "engine": engine,
                    "session": session,
                    "deferred_fleet": reader,
                    "multiplexer": fleet_mux,
                }
                try:
                    await import_missing_own_packs(
                        engine=engine,
                        session=session,
                        action_policies=action_policies,
                        served_url=served_url,
                        before=lambda: install_catalog_authorities(**authorities),
                        connectors_first=lambda: _connectors_first(fleet_mux.fleet),
                        keep=fleet_mux.fleet.bodies.keep,
                    )
                    # An older release of the own packs, in the mode without sign-in.
                    await provision_local_content(
                        engine=engine,
                        session=session,
                        action_policies=action_policies,
                        served_url=served_url,
                    )
                    boot_mark("catalog_compose_started")
                    await compose_catalog_authorities(**authorities)
                    boot_mark("catalog_compose_done")
                finally:
                    fleet_mux.fleet.own_packs_tried.set()

    def onboard() -> None:
        # Register, attest and import each child catalog, then renew leases.
        # A fault logs and retries; it never blocks or stops serving.
        from arbora.fleet.onboarding_service import start_fleet_onboarding
        from arbora.mcp_server.bootstrap import _refresh_process_authority
        from arbora.security.process_authority import LeaseRenewalAuthority

        with use_actor(session.actor), use_session(session):
            start_fleet_onboarding(
                gateway=gateway,
                engine=engine,
                session=session,
                multiplexer=fleet_mux,
                virtual_catalog=fleet_mux.fleet.virtual_catalog,
                declarations=fleet_mux.fleet.declarations,
                action_policies=action_policies,
                feature_schema=feature_schema,
                engine_address=engine_address,
                # The pass renews the host's process lease itself when it
                # nears expiry, instead of waiting on the supervisor (R041.20.1).
                renew_authority=LeaseRenewalAuthority(
                    session, lambda: _refresh_process_authority(authority, session)
                ),
                after_pass=after_pass,
                # The packs go in meanwhile; only the read of the catalog waits.
                catalog_ready=lambda: reader.installed,
                fleet_start=fleet_start,
            )

    def reestablish() -> None:
        # Renew the process lease in place (the captured session is kept), so
        # the repeated composition runs under a live engine session.
        from arbora.mcp_server.bootstrap import _refresh_process_authority

        _refresh_process_authority(authority, session)

    async def renew_receipt() -> None:
        from arbora.epistemic import temporary_client_scope
        from arbora.mcp_server.receipt_renewal import renew_receipt_from_own_content

        with use_actor(session.actor), use_session(session):
            async with temporary_client_scope():
                await renew_receipt_from_own_content(
                    engine=engine,
                    session=session,
                    declarations=fleet_mux.fleet.declarations,
                    action_policies=action_policies,
                    served_url=served_url,
                )

    return start_catalog_warmup(
        slot,
        compose,
        beside=onboard,
        reestablish=reestablish,
        renew_receipt=renew_receipt,
    )


def _start_of(invocation: Any) -> Any:
    """The start that the composed host reports on, or one of its own without a host."""
    from arbora.observability.start_machine import ArboraStart

    return ArboraStart() if invocation is None else invocation.start


def _stop_start(arbora_start: Any, fleet_start: Any) -> None:
    """End the start, and the handshakes if it came that far."""
    arbora_start.stop()
    if fleet_start is not None:
        fleet_start.stop()


def _report_cores(host_context: Any) -> None:
    """Let the health report say how many cores arbora may use (ARBORA-HOST-R052.1)."""
    from arbora.core.compute_capacity import HEALTH_PROBE, ComputeCapacity

    probes = host_context.observability.health.probes
    probes.bind(HEALTH_PROBE, ComputeCapacity().probe)


def _announce(network_serving: Any, host: str, port: int) -> None:
    """Tell the web interface in this process where arbora listens."""
    from arbora.webui_host.own_address import announce_own_address

    if network_serving is not None:
        announce_own_address(host, port, tls=bool(network_serving.tls_certfile))


def _log_to_stderr() -> None:
    """The log of the start, on stderr: stdout belongs to the protocol."""
    logging.basicConfig(
        level=logging.INFO,
        stream=sys.stderr,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


def mcp_server(
    *,
    invocation: HostedInvocation | None = None,
    browser_boundary_factory: BrowserBoundaryFactory | None = None,
    identity_lifecycle: IdentityLifecycle | None = None,
) -> None:
    """``arbora`` MCP server entry point (registered as console_scripts).

    Thin FastMCP wrapper following the standard ``mcp_server.py`` template: it
    serves ONLY the MCP tool surface, over ``stdio`` or ``streamable-http``,
    selected by the standard ``--transport/--host/--port`` args
    from :func:`create_mcp_server`. The REST API (``/graph/*``, ``/sessions``,
    ``/goals``, ``/tools``) is centralized in the API gateway
    (:mod:`arbora.gateway`) — see :func:`_mount_rest_routes`.
    """
    from arbora.mcp_server.static_answers import print_usage_or_version

    if print_usage_or_version(sys.argv[1:]):
        return
    _log_to_stderr()
    logger.info("arbora runs from %s", Path(__file__).resolve().parents[1])
    boot_mark("main_entered")
    from arbora.core.settings import load_config

    load_config()  # resolve settings through the one shared XDG config.json
    from arbora.fleet.declared_addresses import declares
    from arbora.security.service_addresses import bind_address_rule

    bind_address_rule(declares)  # before any connection to a fleet server
    from arbora.core.environment_manifest import enforce_startup
    from arbora.mcp_server.backing.server_parser import create_mcp_parser
    from arbora.mcp_server.serving_options import parse_serving_options
    from arbora.security.anonymous import validate_startup

    enforce_startup()  # refuses before any listener, child process or engine call
    startup_args = parse_serving_options(create_mcp_parser)
    early_session = None
    from arbora.mcp_server.host_context import build_host_context

    host_context = build_host_context()
    boot_mark("host_context_built")
    validate_startup(startup_args, host_context.config)
    from arbora.fleet.launch_gate import note_served
    from arbora.identity.ports import web_sign_in

    note_served(str(getattr(startup_args, "transport", "stdio")), host_context.config)
    web_sign_in(host_context.config)
    from arbora.security.error_surface import bind_errors

    bind_errors(host_context.observability.errors)
    if invocation is None:
        invocation, early_session = (
            _served_invocation(
                host=host_context, browser_boundary_factory=browser_boundary_factory
            )
            if browser_boundary_factory is not None
            else _served_invocation(host=host_context)
        )
    bind_a2a_decision(host_context, invocation)
    bind_signed_ingress(host_context, invocation)
    bind_metric_evidence(host_context, invocation)
    bind_ranking(host_context, invocation)
    boot_mark("served_invocation_built")
    install_gateway_application(
        invocation,
        gateway=host_context.gateway,
        fleet=host_context.fleet,
        engine_provider=host_context.engine.served,
        caches=host_context.caches,
    )
    from arbora.host_bindings import bind_health_probes, bind_messaging_ports

    bind_messaging_ports(
        host_context.engine.served,
        host_context.caches.tools,
        host_context.observability.signals.runtime,
    )
    chats = _chats_of(host_context, invocation)
    from arbora.agent_host.port_backends import HostSeams
    from arbora.agent_host.sandbox_boundary import boundary_verified

    run_composition = {
        "services": invocation.services,
        "seams": HostSeams(
            changeset=_changeset_seams(invocation),
            question_schema=getattr(invocation, "ranking_feature_schema", None),
            sandbox_verified=boundary_verified,
            action_policy=lambda: host_context.policy.action_policies.for_engine(
                host_context.engine.served()
            ),
        ),
    }
    bind_health_probes(
        host_context.observability.health,
        host_context.engine.served,
        host_context.gateway,
    )
    bind_invocation_probes(host_context, invocation)
    _preflight_mcp_sdk_floor()
    telemetry = host_context.observability.telemetry
    _configure_arbora_otel(telemetry)
    _configure_telemetry_engine_otel(telemetry)
    boot_mark("telemetry_configured")
    write_env("IS_KG_SERVER", "true")
    from arbora.mcp_server.shared_modules import load_shared_modules

    load_shared_modules()  # before the first thread
    args, mcp, middlewares = runtime._build_server(
        invocation=invocation, host=host_context
    )
    boot_mark("server_built")
    from arbora.security.anonymous import validate_startup

    validate_startup(args, host_context.config)
    content = _register_semantic_content(mcp, host_context.observability.health.probes)
    fleet_catalog_reader = host_context.fleet.catalog_reader

    # Apply the middleware stack assembled by the factory.
    for middleware in middlewares:
        mcp.add_middleware(middleware)

    # Fold in the MCP fleet (retires the standalone mcp-multiplexer): the
    # intent tools reach it — find discovers, act calls, manage mounts — so no
    # tool is added to the served list. Attached AFTER the factory middlewares
    # so identity/auth is already applied. A failure here is NOT survivable: the
    # previous `except Exception: logger.error(...)` downgraded it to a log line
    # and served a silently wrong surface. Fail loud, preserving __cause__.
    # CONCEPT:MERISTEM-ECO.mcp.fleet-meta-tools-always-on
    # Inject arbora's own embedding model so fleet tool search ranks by
    # query↔description MEANING (semantic), not just literal token overlap.
    fleet_mux = _attach_fleet_runtime(
        mcp, fleet_catalog_reader, host_context.fleet, host_context.authority
    )
    boot_mark("fleet_runtime_attached")
    # ARBORA-FLEET-R099: the use-case questions are native prompts from the
    # first start; the controller re-evaluates its gating after every
    # onboarding pass (the after_pass hook below).
    usecase_prompts = _bind_usecase_prompts(
        mcp, fleet_mux, host_context.fleet.declarations
    )
    _tell_use_cases(invocation, usecase_prompts)
    # The harness's thin client host fails closed until arbora registers
    # its native toolset, fleet catalog and session keepalive bindings.
    from arbora.mcp_server.harness_ports import bind_host_ports_of

    bind_host_ports_of(host_context, multiplexer=fleet_mux, **run_composition)
    _bind_served_fleet(invocation, fleet_mux, fleet_catalog_reader)
    from arbora.identity.ports import bind_actor_exchange

    bind_actor_exchange(host_context.fleet)
    from arbora.fleet.credential_reuse import bind_credential_reuse

    bind_credential_reuse(host_context.fleet, invocation)
    from arbora.mcp_server.usecase_workflows import workflow_refresh

    workflows = workflow_refresh(invocation, host_context.runs.a2a)
    door = _register_resident_surface(
        mcp, fleet_mux, invocation, host_context.caches.tools
    )
    boot_mark("resident_surface_registered")

    transport = getattr(args, "transport", "stdio")
    host = getattr(args, "host", "127.0.0.1")
    port = int(getattr(args, "port", 8000))
    network_serving = build_network_serving_config(args)
    _announce(network_serving, host, port)

    bootstrap_session = early_session or runtime._mint_process_session(
        transport, host_context.caches.jwks, host_context.config
    )
    host_context.authority.bind_session(
        bootstrap_session if transport == "stdio" else None
    )
    # The door's own reads (ARBORA-OPS-R021.4.5.1.2.1) need the process
    # identity on a network transport too; no request path falls back to it.
    host_context.authority.bind_door_session(bootstrap_session)
    health = host_context.observability.health
    runtime._start_process_authority_supervisor(
        host_context.authority, bootstrap_session, health
    )
    if identity_lifecycle is not None:
        # ARBORA-IDENTITY-R030.4: arbora reconciles its own OAuth clients.
        identity_lifecycle.start(health.identity)
    # Readiness probes the live fleet/goal authority, which is a real graph read
    # and therefore needs a bound session. the authority's session slot is deliberately
    # None on network transports (it is a stdio fallback, and must not become a
    # way for a request path to pick up identity it never authenticated), so
    # readiness gets its own narrowly-scoped handle on the process authority.
    # Without this the probe measured its own missing identity instead of the
    # authority, reported the goal store `unavailable`, and held /health/ready
    # at 503 forever on every served deployment.
    readiness_authority_owner = runtime._set_readiness_authority(
        health, bootstrap_session
    )

    # ARBORA-FLEET-R101.30: every configured server is known from here on, and switched
    # off until the engine has said what was changed at run time.
    from arbora.fleet.fleet_start import (
        install_configured_fleet,
        start_configured_fleet,
    )

    install_configured_fleet(fleet_mux)
    from arbora.observability.start_machine import StartEvent

    arbora_start = _start_of(invocation).bind(health.probes)
    _report_cores(host_context)
    fleet_start = None
    co_service_supervisor = None
    catalog_warmup = None
    background_host = None
    try:
        from arbora.epistemic import lasting_engine_loop
        from arbora.mcp_server.serving_options import log_startup

        ENGINE_LOOP.open(
            lasting_engine_loop(host_context.config.engine_loop_connections)
        )
        log_startup(logger, transport, host_context.caches.tools.projection, fleet_mux)

        from arbora.security.request_identity import (
            apply_served_security_profile,
        )

        # Network transports serve many clients at once: enforce server-validated
        # identity + tenant scoping, or fail loud (CONCEPT:MERISTEM-OS.identity.authenticated-identity-enforcement). No-op for stdio.
        apply_served_security_profile(
            transport,
            host_context.config,
            transport_auth_configured=(
                str(getattr(args, "auth_type", "none") or "none").lower() != "none"
            ),
        )

        # Stdout purity on the stdio transport needs no call here: it is owned
        # fd-level by the MCP SDK's own ``stdio_server()`` for the scope of the
        # later stdio-serve call below (see the "Stdio JSON-RPC purity" note in
        # server_factory.py) — that covers every co-service thread started
        # below too, since they share this process's file-descriptor table for
        # as long as serving blocks. The residual window before that call
        # claims fd 1 (engine bootstrap, co-service startup, this function
        # itself) is covered by the static "no print() in the served package"
        # gate (``scripts/check_no_stdout_writes.py``), not a runtime patch.
        # No-op for network transports either way (they don't own stdout as a
        # protocol channel).

        # Bind the minted process session (+ its verified actor) as ambient
        # authority before engine bootstrap. An explicit client role remains a
        # hard serving-plane boundary; this entrypoint never promotes itself to
        # the host that owns maintenance, workers, or autonomous loops.
        config = host_context.config
        from arbora.security.actor_context import use_actor
        from arbora.security.session import use_session

        with use_actor(bootstrap_session.actor), use_session(bootstrap_session):
            boot_mark("engine_bootstrap_started")
            from arbora.agent_runs import load_model_library
            from arbora.mcp_server.host_start import beside_the_start

            libraries_loaded = beside_the_start(
                partial(load_model_library, host_context.config)
            )
            runtime._start_engine_bootstrap(
                host_context.engine.served(), bootstrap_session, host_context.authority
            )
            boot_mark("engine_bootstrap_done")

            # A fresh store has no tenant or `__control__` graph; leases, queues
            # and workers read them, so create them before anything else runs.
            from arbora.semantic_provisioning import ensure_base_graphs

            base_graphs = asyncio.run(
                ensure_base_graphs(
                    engine=host_context.engine.served(), session=bootstrap_session
                )
            )
            logger.info("Arbora base graphs ensured: %s", base_graphs)
            boot_mark("base_graphs_ensured")
            arbora_start.fire(StartEvent.ENGINE_ANSWERED)

            # The records first, then the handshakes, beside the rest of the start
            # (ARBORA-FLEET-R101.30): no switched-off server is ever contacted.
            fleet_start = start_configured_fleet(
                fleet_mux,
                host_context.engine.served(),
                bootstrap_session,
                action_policies=host_context.policy.action_policies,
                arbora_start=arbora_start,
                payment_servers=host_context.config.fleet_payment_servers,
            )
            boot_mark("fleet_started")

            from arbora.mcp_server.action_rule_probe import action_rules_probe

            host_context.observability.health.probes.bind(
                "action_rules", action_rules_probe(host_context.engine.served())
            )

            # Versioned data migrations of persisted records, under the process
            # authority, before any reader (the action-policy ledger) runs.
            from arbora.data_migrations import run_data_migrations

            run_data_migrations(host_context.engine.served())
            boot_mark("data_migrations_done")

            # The checks that refuse a start run here; what the host does beside its
            # callers starts once it serves (ARBORA-HOST-R042, ARBORA-HOST-R051.3).
            from arbora.mcp_server.host_start import (
                run_process_startup,
                start_background_services,
            )

            run_process_startup(invocation)
            boot_mark("host_processes_started")

            # Self-composing co-services, phase 2: messaging now that a real engine
            # exists. Credentials keep outbound sending available, but the explicit
            # MESSAGING_INTAKE_ENABLED deployment intent (false by default) is the
            # only way this request container may enter the shared native lease
            # boundary. When ENABLE_WEB_UI is true, the packaged overstory is
            # started in-process by this same supervisor as a separately bound,
            # independently restartable co-service.
            co_service_supervisor = start_composed_services(
                bootstrap_session,
                host_context.engine.served(),
                action_policies=host_context.policy.action_policies,
                tools=host_context.caches.tools,
                browser=host_context.browser,
                telemetry=host_context.observability.telemetry,
                host=host_context,
                settings=config,
                messaging_intake_enabled=config.messaging_intake_enabled,
                served_network=transport == "streamable-http",
                session_boundary=invocation.browser_boundary if invocation else None,
            )
            boot_mark("composed_services_started")
            libraries_loaded()
            boot_mark("libraries_loaded")

        boot_mark("serving")
        arbora_start.fire(StartEvent.SERVE)
        content.begin()
        background_host = start_background_services(
            invocation, host_context.observability.errors, chats
        )
        # ARBORA-FLEET-R078: the catalog authorities compose on a
        # background thread, so arbora binds and serves at once; a slow or
        # failing engine call is retried there and never exits the process.
        # Fleet onboarding runs beside it.
        from arbora.mcp_server.own_packs import own_served_url

        catalog_warmup = _start_catalog_warmup(
            host_context.caches.warmup,
            host_context.engine.served(),
            bootstrap_session,
            fleet_catalog_reader,
            fleet_mux,
            host_context.policy.action_policies,
            host_context.authority,
            host_context.gateway,
            getattr(invocation, "decision_feature_schema", None),
            after_pass=_after_pass(mcp, usecase_prompts, door, workflows),
            served_url=own_served_url(host, port),
            engine_address=served_engine_address(host_context.config),
            fleet_start=fleet_start,
        )
        if transport == "stdio":
            mcp.run(transport="stdio", show_banner=False)
        elif transport == "streamable-http":
            if network_serving is None:
                raise RuntimeError("network serving configuration is required")
            from arbora.security.anonymous import network_run_kwargs

            mcp.run(
                transport="streamable-http",
                show_banner=False,
                host=host,
                port=port,
                **network_run_kwargs(
                    network_serving.fastmcp_run_kwargs(),
                    host_context.caches.jwks,
                    host_context.policy.ingress,
                ),
            )
        else:
            raise ValueError("arbora transport must be 'stdio' or 'streamable-http'")
    finally:
        _stop_start(arbora_start, fleet_start)
        if catalog_warmup is not None:
            catalog_warmup.stop()
        if background_host is not None:
            background_host.stop()
        if co_service_supervisor is not None:
            co_service_supervisor.stop_all()
        host_context.authority.bind_session(None)
        host_context.authority.bind_door_session(None)
        runtime._stop_process_authority_supervisor(
            host_context.authority, health, close_lease=True
        )
        if identity_lifecycle is not None:
            identity_lifecycle.stop(health.identity)
        runtime._release_readiness_authority(health, readiness_authority_owner)
        # Best-effort teardown of any lazily-mounted fleet children.
        if fleet_mux is not None:
            try:
                asyncio.run(fleet_mux.aclose())
            except Exception as exc:  # best-effort teardown of a lazily-mounted fleet child at process exit
                logger.warning("fleet loader close failed: %s", exc, exc_info=True)
        # Last, because everything above may still ask the engine.
        ENGINE_LOOP.close()
