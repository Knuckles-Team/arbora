"""Compose the operation-invoke API that the served ``arbora`` process mounts.

The served process exposes ``POST <prefix>/v1/ops/<op_id>`` and the hosted
A2A operation bridge through one :class:`HostedInvocation`. This module joins
the parts that already exist:

* the generated operation registry (``registry_factory.served_registry``);
* the caller and service EG client factories and the bound operation runtime
  (``arbora.api.invoke.bootstrap``) over one :class:`EpistemicClientPool`;
* the EG control-lease plan store;
* the policy gate in the configured Eunomia mode;
* a provider input check for engine-bound operations (the engine validates
  the request shape itself);
* the fleet-call effect of the governed fleet gateway, when the served root
  supplies one.

The process authority is the session the serving lifecycle mints. It is read
at call time, so a renewed process credential applies without a rebuild.
"""

from __future__ import annotations

import re
import secrets
import time
from collections.abc import Callable, Coroutine, Mapping
from functools import partial
from typing import Any

from arbora.access.action_policy import ActionPolicies
from arbora.api.invoke.approval_seeding import TenantSeeds
from arbora.core.environment import read_env
from arbora.core.settings import RuntimeConfig
from arbora.identity.ports import BrowserBoundaryFactory, web_page
from arbora.mcp_server.approval_seed import add_approval_rules
from arbora.mcp_server.served_background import (
    _background_services,
    _chained_startup,
    _identity_port,
    _scim_ports,
    _scm_ingress,
    _with_loop_worker,
    _with_observer_drain,
)
from arbora.mcp_server.served_engine import no_process_session
from arbora.mcp_server.served_finance import (
    _delegated_subject_check,
    _with_city_ports,
    _with_finance_change_ports,
    _with_finance_import_ports,
    _with_finance_read_port,
    _with_finance_schedule_host,
    _with_market_compute_port,
    _with_world_port,
)
from arbora.mcp_server.served_schema import (
    _rank_schema_lookup,
    validate_provider_schema,
)
from arbora.mcp_server.startup_publications import (
    _bound_to_process,
    _publication_probes,
    _with_startup_publications,
)
from arbora.security.key_cache import JwksCache

__all__ = [
    "PoolLeases",
    "PoolRuns",
    "refused_fleet_effect",
    "compose_served_invocation",
    "served_invocation_from_settings",
    "validate_provider_schema",
]

#: The lease kind of console plans in the EG control-lease allowlist.


class PoolLeases:
    """``control_leases`` as the process, bound for each call.

    ``as_process()`` yields the engine client under the claims of the process. The bound
    claims matter: the pool shares one client, and inside an operation it speaks for the
    caller until somebody binds other claims.
    """

    def __init__(self, as_process: Callable[[], Any]) -> None:
        self._as_process = as_process

    def __getattr__(self, name: str) -> Any:
        async def call(*args: Any, **kwargs: Any) -> Any:
            async with self._as_process() as client:
                return await getattr(client.control_leases, name)(*args, **kwargs)

        return call


class PoolRuns:
    """The record of a run in its tenant's control graph, read as arbora's process."""

    def __init__(self, pool: Any, connect_context: Callable[[str], Any]) -> None:
        self._pool, self._context = pool, connect_context

    async def get(self, *, tenant: str, **which: Any) -> Any:
        from arbora.semantic_provisioning import CONTROL_GRAPH

        async with self._pool.bind(self._context(tenant), CONTROL_GRAPH) as client:
            return await client.work_items.get(tenant=tenant, **which)


async def refused_fleet_effect(
    _op: Any, params: Mapping[str, Any], _caller: Any
) -> Any:
    """Refuse ``fleet.call`` until the served root composes the governed fleet ops.

    The governed gateway (``arbora.fleet.gateway_ops.compose_fleet_gateway``)
    needs the multiplexer operation service, which the served root does not
    compose yet; ``fleet.call`` fails closed instead of calling ungoverned.
    """
    from arbora.api.invoke.pipeline import OperationRefused

    del params
    raise OperationRefused(
        "UNAVAILABLE", {"reason": "governed fleet calls unavailable"}
    )


def _with_ingest_runner(
    bindings: Mapping[str, Any] | None,
    pool: Any,
    graph: str,
    work_session: Callable[[], Any] | None = None,
) -> Mapping[str, Any] | None:
    """Bind the connector-source ``ingest_runner`` over the fleet gateway.

    ARBORA-OPS-R020.6.3: the runner reaches connectors through the governed
    ``fleet_gateway`` binding and the engine through the served pool.
    """
    if not bindings or "fleet_gateway" not in bindings or "ingest_runner" in bindings:
        return bindings
    from arbora.api.domain.ingest.source_readers import (
        administrators_only,
        for_each_person,
    )
    from arbora.ingest.connector_sources import ConnectorIngestRunner
    from arbora.mcp_server.served_engine import SessionRoutedClient
    from arbora.semantic_provisioning import CONTROL_GRAPH

    runner = ConnectorIngestRunner(
        fleet=bindings["fleet_gateway"],
        # Each request speaks for the session around it: the caller, or the process
        # where the runner says so. Without a session it is refused.
        data=SessionRoutedClient(pool, graph),
        control=SessionRoutedClient(pool, CONTROL_GRAPH),
        readers_of=(readers := bindings.get("source_readers", administrators_only)),
        per_person=getattr(readers, "per_person", for_each_person),
        work_session=work_session,
    )
    return {**bindings, "ingest_runner": runner}


def _with_a2a_fork(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the conversation fork port (ARBORA-A2A-R001.3.1).

    The port holds the caller's A2A storage and the run worker; both exist only
    once the A2A application is mounted, which binds them into this port.
    """
    if bindings is None or "a2a_fork" in bindings:
        return bindings
    from arbora.a2a.fork import ForkRuns

    return {**bindings, "a2a_fork": ForkRuns()}


def _with_workstream_tools(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the workstream tool set holder (ARBORA-HARNESS-PLUGINS-R017).

    ``workstream.attach`` and the multiplexer share it; the fleet composition
    binds the multiplexer end once the gateway exists.
    """
    if bindings is None or "workstream_tool_loader" in bindings:
        return bindings
    from arbora.fleet.workstream_tools import WorkstreamTools

    return {**bindings, "workstream_tool_loader": WorkstreamTools()}


def _fleet_declarations(bindings: Mapping[str, Any] | None) -> Any:
    """The fleet's captured declarations the host bound, when it bound a fleet."""
    return None if bindings is None else bindings.get("fleet_declarations")


def _fork_port(bindings: Mapping[str, Any] | None) -> Any:
    """The composed fork port, which the A2A application binds once mounted."""
    return dict(bindings or {}).get("a2a_fork")


def _with_a2a_peer_transport(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the hub-federation peer transport (ARBORA-A2A-R024).

    A peer is reached through the one SDK A2A client; its credential resolves per
    forward from the registry reference and is never held here.
    """
    if bindings is None or "a2a_peer_transport" in bindings:
        return bindings
    from arbora.a2a.peer_transport import A2APeerTransport

    return {**bindings, "a2a_peer_transport": A2APeerTransport()}


def _with_usecase_runs(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the use-case run gate over the bundled catalogue (ARBORA-FLEET-R100.1)."""
    if bindings is None or "usecase_runs" in bindings:
        return bindings
    from arbora.usecase.catalogue import bundle_path, load_usecase_catalogue
    from arbora.usecase.run_gate import UsecaseRunGate

    bundle = bundle_path()
    if not bundle.is_file():
        return bindings
    return {**bindings, "usecase_runs": UsecaseRunGate(load_usecase_catalogue(bundle))}


def _with_meeting_summarizer(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the meeting ports: the fleet summarizer, policy admission and engine reads (ARBORA-OPS-R065.3)."""
    if bindings is None or "meeting_summarizer" in bindings:
        return bindings
    from arbora.api.ops.meeting_engine import (
        EngineMeetingFinal,
        EngineMeetingTranscript,
        FleetPolicyAdmission,
    )
    from arbora.api.ops.meeting_fleet import FleetMeetingSummarizer

    ports = {
        "meeting_summarizer": FleetMeetingSummarizer(),
        "meeting_provider_admission": FleetPolicyAdmission(),
        "meeting_transcript": EngineMeetingTranscript(),
        "meeting_final": EngineMeetingFinal(),
    }
    return {**ports, **bindings}


def _with_fleet_source_executor(
    bindings: Mapping[str, Any] | None,
    pool: Any,
    graph: str,
    process_session: Callable[[], Any] = no_process_session,
) -> Mapping[str, Any] | None:
    """Expose the governed foreign-source reader to internal query paths.

    The binding is a factory because a source executor carries the verified
    caller for its fleet gateway calls.  It does not register or approve a
    source; those writes belong to EG's owner-scoped ConnectorPack and
    RegisterForeignSource methods.  Query code receives the same graph-routed
    ``ServedEngine`` and must supply the EG approval receipt and approved
    catalog mapping before calling ``read_approved``.
    """

    if not bindings or "fleet_gateway" not in bindings:
        return bindings
    if "fleet_source_executor" in bindings:
        return bindings
    from arbora.fleet.source_executor import FleetSourceExecutor
    from arbora.mcp_server.served_engine import ServedEngine

    engine = ServedEngine(pool, process_session)

    def source_executor_for(
        caller: Any, *, overall_timeout_s: float = 60.0
    ) -> FleetSourceExecutor:
        return FleetSourceExecutor.from_engine(
            bindings["fleet_gateway"],
            caller,
            engine,
            graph=graph,
            overall_timeout_s=overall_timeout_s,
        )

    def source_binding_for(
        caller: Any,
        source_id: str,
        *,
        overall_timeout_s: float = 60.0,
    ) -> Any:
        """Resolve one approved source in the caller's startup scope.

        Resolution is deliberately lazy: fleet onboarding binds the process
        catalog after invocation composition.  The caller's verified tenant
        and graph are required to match that catalog before a source binding
        is returned; no request field can select another tenant projection.
        """

        from arbora.api.errors import not_served
        from arbora.fleet.source_executor import FleetSourceBinding

        catalog = bindings.get("fleet_virtual_catalog")
        if catalog is None:
            raise not_served(
                "arbora.fleet.virtual_catalog", "MEDULLA-UNIFIED-DATA-PLANE-R037"
            )
        tenant = getattr(caller, "tenant", None)
        session = getattr(caller, "session", None)
        caller_graph = getattr(session, "graph", None)
        if not isinstance(tenant, str) or not isinstance(caller_graph, str):
            raise LookupError("verified caller scope is unavailable")
        source = catalog.approved_source_for(
            source_id,
            scope=(tenant, caller_graph),
        )
        return FleetSourceBinding(
            executor=source_executor_for(caller, overall_timeout_s=overall_timeout_s),
            source=source,
        )

    return {
        **bindings,
        "fleet_source_executor": source_executor_for,
        "fleet_source_binding": source_binding_for,
    }


def _with_nl_federation_planner(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Register the native, read-only NL preparation port when available.

    ``NlQueryPlan`` is generated from the Medulla/EG contract.  A process
    built without that producer artifact remains unbound and therefore cannot
    accidentally fall back to ``NlQueryExplain`` or an Arbora-side planner.
    The source binding is composed first so the later dispatcher can resolve
    the exact owner-scoped catalog entry before opening a foreign read.
    """

    if not bindings or "fleet_source_binding" not in bindings:
        return bindings
    if "nl_federation_planner" in bindings:
        return bindings
    try:
        from medulla.generated import METHOD_IDS
        from medulla.generated import query as generated_query
    except (ImportError, ModuleNotFoundError):
        return bindings
    if "NlQueryPlan" not in METHOD_IDS:
        return bindings
    send_plan = getattr(generated_query, "send_nl_query_plan", None)
    decode_plan = getattr(generated_query, "decode_nl_query_plan", None)
    if not callable(send_plan) or not callable(decode_plan):
        return bindings
    from arbora.api.ops.query_federation import NativeNlQueryPlanPlanner

    return {
        **bindings,
        "nl_federation_planner": NativeNlQueryPlanPlanner(send_plan, decode_plan),
    }


def _with_approval_notices(
    bindings: Mapping[str, Any],
    pool: Any,
    graph: str,
    connect_context: Callable[[str], Any],
    session: Callable[[], Any],
) -> tuple[Mapping[str, Any], Callable[[], Coroutine[Any, Any, Any]]]:
    """Bind the digest channel and the outbox consumers of the serving process.

    ``approvals.digest.send`` delivers through the governed reach notifier to
    the tenant owners (ARBORA-OPS-R918.5.1). The trust-flag notice
    (ARBORA-OPS-R855.3.1) and the approver notice (ARBORA-OPS-R918.6) run as
    one scheduled runner started by the process start-up step. Both send to the
    engine as the process service identity; a pinned engine without the outbox
    shapes refuses ``UNAVAILABLE`` inside each tick (``arbora.pin_lag.medulla``).
    """
    from arbora.api.domain.fleet.approval_notifier import digest_delivery, role_holders
    from arbora.api.domain.fleet.outbox_consumer import OutboxRunner
    from arbora.api.invoke.bootstrap import build_outbox_consumers
    from arbora.messaging.service import ReachNotifier

    async def send(method: str, params: dict[str, Any]) -> Any:
        from medulla.generated import send_by_id

        process = connect_context(str(session().tenant))
        async with pool.bind(process, graph) as client:
            return await send_by_id(client, method, params, graph)

    notifier = ReachNotifier()
    runner = OutboxRunner(
        build_outbox_consumers(send, notifier),
        send,
        graph=graph,
        interval_s=float(read_env("ARBORA_OUTBOX_INTERVAL_S")),
    )

    async def startup() -> None:
        runner.start()

    bound = {
        "approval_digest_delivery": digest_delivery(role_holders(send), notifier),
        "outbox_runner": runner,
    }
    return {**bound, **bindings}, startup


def _bind_late_doors(services: Any, *doors: Any) -> None:
    """Bind each late door to the invoke services once they exist."""
    for door in filter(None, doors):
        door.bind(services)


def _with_capacity(
    bindings: Mapping[str, Any],
    pool: Any,
    graph: str,
    connect_context: Callable[[str], Any],
    session: Callable[[], Any],
    config: RuntimeConfig,
) -> tuple[Mapping[str, Any], Callable[[], Coroutine[Any, Any, Any]]]:
    """Bind the throttle controller, its limiter and the engine verdict sender.

    ARBORA-CAPACITY-R001.4 and R751: a raise asks the engine for its verdict through the
    host's ``Decide`` sender, so the loop can raise as well as narrow.
    """
    if "throttle_registry" in bindings:

        async def nothing() -> None:
            return None

        return bindings, nothing
    from arbora.fleet.capacity_binding import with_capacity

    from .process_send import process_sender

    send = process_sender(pool, connect_context, graph)

    from arbora.api.task_plan_schema import published_pin
    from arbora.fleet.capacity_binding import capacity_verdict_ask

    def tenant_pin(tenant: str) -> Any:
        return published_pin(bindings.get("task_plan_schema_pins"), tenant)

    ask = capacity_verdict_ask(
        send,
        graph=graph,
        feature_schema=tenant_pin,
        principal=lambda: str(session().actor.actor_id),
    )
    from arbora.core.model_registry import model_entry
    from arbora.fleet.capacity_binding import model_capacity_ask
    from arbora.fleet.model_slots import ModelObservations, declared_bounds

    observations = ModelObservations()

    async def model_ask(endpoint: str) -> Any:
        """One engine ``model_capacity`` question for one configured endpoint (R752)."""
        tenant = str(session().tenant)

        async def decide(request: dict[str, Any]) -> Any:
            return await send("Decide", {"request": request}, tenant)

        async def observed(name: str) -> Any:
            bounds = declared_bounds(
                model_entry(name, config=config),
                now_ms=observations.clock_ms(),
            )
            return observations.recorded(name), bounds

        return await model_capacity_ask(
            decide, observed, tenant=tenant, feature_schema=tenant_pin(tenant)
        )(endpoint)

    capacity_bindings, capacity_startup = with_capacity(
        {
            "capacity_ask": ask,
            "model_capacity_ask": model_ask,
            "model_observations": observations,
            **bindings,
        },
        send,
        aimd_section=read_env("ARBORA_CAPACITY_AIMD"),
    )

    async def startup() -> None:
        from arbora.core.model_registry import model_entries
        from arbora.fleet.model_slots import warn_undeclared_endpoints

        warn_undeclared_endpoints(model_entries(config))
        await capacity_startup()

    return capacity_bindings, startup


def _with_projection_reader(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the engine schema-projection reader (ARBORA-OPS-R052.3).

    The reader sends the engine list variant under the verified caller's own
    session; a process without bindings leaves it unbound and
    ``query.projections`` refuses ``UNAVAILABLE``.
    """
    if bindings is None or "projection_reader" in bindings:
        return bindings
    from arbora.api.ops.projections import EngineProjectionReader

    return {**bindings, "projection_reader": EngineProjectionReader()}


def _with_tenant_graph_store(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the engine-backed tenant graph store (ARBORA-OPS-R964)."""
    if bindings is None or "tenant_graph_store" in bindings:
        return bindings
    from arbora.api.ops.tenant_graphs import EngineTenantGraphStore

    return {**bindings, "tenant_graph_store": EngineTenantGraphStore()}


def _with_connector_sources(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the incident source and the desired-status reader (ARBORA-OPS-R973, R977)."""
    if bindings is None:
        return bindings
    from arbora.api.ops.incident_source import FleetIncidentSource
    from arbora.core.settings import mcp_config_path
    from arbora.mcp_server.connector_desired import (
        ControlPlaneDesiredStatus,
        FleetCatalogDesiredSource,
    )

    return {
        "incident_source": FleetIncidentSource(),
        "connector_desired_status": ControlPlaneDesiredStatus(
            bindings.get(
                "connector_repository", FleetCatalogDesiredSource(mcp_config_path)
            )
        ),
        **bindings,
    }


def _with_operation_ports(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the operation ports the handlers call instead of importing a subsystem (R038.1)."""
    if bindings is None:
        return bindings
    from arbora.api.ops.ports import PORTS_BINDING
    from arbora.mcp_server.operation_ports import build_operation_ports

    return {PORTS_BINDING: build_operation_ports(), **bindings}


def _with_host_config(
    bindings: Mapping[str, Any] | None, config: RuntimeConfig
) -> Mapping[str, Any] | None:
    """Bind the host's config so an operation reads it from its context services."""
    if bindings is None:
        return bindings
    return {"config": config, **bindings}


def _with_host_owned_state(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the objects the host owns for operations: the outbound A2A peer registry
    (ARBORA-A2A-R001.7) the widget last-rows cache and the heartbeat rate fence."""
    if bindings is None:
        return bindings
    from arbora.api.ops.a2a_peers import build_peer_registry
    from arbora.api.ops.ecosystem import LastRows
    from arbora.api.ops.presence import HeartbeatFence

    return {
        "a2a_peers": build_peer_registry(),
        "widget_rows": LastRows(),
        "heartbeat_fence": HeartbeatFence(),
        **bindings,
    }


def _with_delivery_ports(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the six delivery ports to the host (ARBORA-OPS-R896.9, R896.10, R896.12).

    The lane authority, the run starter, the identity links, the source access, the owner
    receipts and the code-host connector each act as the verified caller of one request.
    Without them an assignment queues and no event is stamped. A port the host already
    bound is kept.
    """
    if bindings is None:
        return bindings
    from arbora.api.ops.delivery_ports import delivery_bindings
    from arbora.mcp_server.backing.tools import engine_tools

    def lane_client(graph: str) -> Any:
        return engine_tools._client_for(graph)  # noqa: SLF001

    return {**delivery_bindings(lane_client), **bindings}


def _with_provisioning_ports(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the fleet-backed rollback dispatcher and scale actuator (ARBORA-FLEET-R024.12).

    The engine makes no connector call, so both act through one governed
    ``fleet.call`` to the container-manager connector. A port the host already bound
    is kept.
    """
    if bindings is None:
        return bindings
    from arbora.fleet.scaling.fleet_actuator import FleetScaleActuator, deploy_rollback

    return {
        "deploy_rollback": deploy_rollback,
        "scale_actuator": FleetScaleActuator(),
        **bindings,
    }


def _with_scale_ports(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the scale reconciler over engine WorkItems and the graph authority (R024.14, R024.15).

    The ledger is the engine's WorkItems (claim, lease and expiry fence the controller,
    the idempotency key holds the identity), the verdict is the engine's ``Decide``
    answer and the authority snapshot is read from graph nodes as the verified caller;
    Arbora keeps none of them. A port the host already
    bound is kept; the reconciler needs the WorkItem engine and the scale actuator.
    """
    if bindings is None:
        return bindings
    from arbora.api.domain.fleet.scaling.graph_authority import GraphScaleAuthority
    from arbora.fleet.scaling.engine_policy import EngineScalePolicy
    from arbora.fleet.scaling.scaling_intent_reconciler import ScaleIntentReconciler
    from arbora.fleet.scaling.work_item_ledger import WorkItemScaleIntentLedger

    bound = {"scale_authority": GraphScaleAuthority(), **bindings}
    engine, actuator = bound.get("task_plan_work_engine"), bound.get("scale_actuator")
    if "scale_reconciler" in bound or engine is None or actuator is None:
        return bound
    reconciler = ScaleIntentReconciler(
        WorkItemScaleIntentLedger(engine), actuator, policy=EngineScalePolicy()
    )
    return {"scale_reconciler": reconciler, **bound}


def _with_security_evaluation(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the engine security evaluation (ARBORA-OPS-R051.3).

    The engine selects the probes and judges their scores. The probe runner is the
    harness adapter the host supplies as ``security_probe_runner``; without it
    ``security.evaluate`` refuses ``UNAVAILABLE`` before any probe starts.
    """
    if bindings is None or "security_evaluation" in bindings:
        return bindings
    from arbora.api.ops.security_eval import EngineSecurityEvaluation

    return {**bindings, "security_evaluation": EngineSecurityEvaluation()}


def _with_operator_audit(
    bindings: Mapping[str, Any] | None, process_audit: Any
) -> Mapping[str, Any] | None:
    """Bind the operator-only audit chain behind pin-lag (ARBORA-OPS-R052.5).

    The adapter is always composed; it records and reads only once the pinned engine
    serves the operator chain, and ``ops.doctor`` names what is missing until then.
    """
    if bindings is None or "operator_audit" in bindings:
        return bindings
    from arbora.api.ops.operator_audit import EngineOperatorAudit

    return {**bindings, "operator_audit": EngineOperatorAudit(process_audit)}


def _with_ops_admin(
    bindings: Mapping[str, Any] | None, config: RuntimeConfig
) -> Mapping[str, Any] | None:
    """Bind this host's checks, settings and rules (ARBORA-OPS-R024.5)."""
    if bindings is None:
        return bindings
    from arbora.mcp_server.served_ops_admin import HostOperations, HostPolicy

    return {
        "policy_reader": HostPolicy(config),
        "ops_admin_store": HostOperations(config, bindings.get("health")),
        **bindings,
    }


def _with_federation_sources(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the engine foreign-source catalog (ARBORA-OPS-R019.1).

    Each request binds it to the caller's own session; the engine holds the record,
    its owner and its grantees. Without bindings the operations refuse ``UNAVAILABLE``.
    """
    if bindings is None or "federation_sources" in bindings:
        return bindings
    from arbora.api.ops.federation import EngineForeignSources

    return {**bindings, "federation_sources": EngineForeignSources()}


def _with_retriever(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the engine-backed retriever and plan decision (ARBORA-OPS-R053.3).

    ``retrieval.search``, ``retrieval.freshness`` and ``retrieval.space`` share the
    one ``retriever``; each request binds it to the caller's own session. Without
    bindings the operations refuse ``UNAVAILABLE``.
    """
    if bindings is None:
        return bindings
    from arbora.api.ops.retrieval_space import EngineRetrievalPlan, EngineRetriever

    adapters = {
        "retriever": EngineRetriever(),
        "retrieval_plan": EngineRetrievalPlan(),
    }
    return {**{k: v for k, v in adapters.items() if k not in bindings}, **bindings}


def _with_host_adapters(
    bindings: Mapping[str, Any] | None,
) -> Mapping[str, Any] | None:
    """Bind the harness adapters the host supplies (ARBORA-OPS-R051.3, R055.2).

    ``security_probe_runner`` submits ``agents.run`` through the governed step
    pipeline. ``process_terminator`` ends one process through the host's per-run
    sandbox process table, resolved when the termination is applied; with no
    table composed it refuses ``UNAVAILABLE``.
    """
    if bindings is None:
        return bindings
    from arbora.agent_host.port_backends import PROCESS_TABLE
    from arbora.api.ops.host_adapters import (
        HarnessProbeRunner,
        SandboxProcessTerminator,
    )

    adapters = {
        "security_probe_runner": HarnessProbeRunner(),
        "process_terminator": SandboxProcessTerminator(PROCESS_TABLE.current),
    }
    return {**{k: v for k, v in adapters.items() if k not in bindings}, **bindings}


def _approval_authority(config: Any, bindings: Any, *process: Any, key: Any) -> Any:
    """The one check of approvals, as the process identity (ARBORA-OPS-R918.15)."""
    from arbora.api.ops.approval_ports import compose_approval_authority

    admin = (bindings or {}).get("identity_admin")
    return compose_approval_authority(*process, admin=admin, config=config, key=key)


def _bypass_of(
    authority: Any, bindings: Mapping[str, Any] | None, runtime: Any, graph: str
) -> Any:
    """What arbora approves in a person's place, with the daily reminder (R918.29)."""
    if authority is None:
        return None
    from arbora.access.bypass import BYPASS_FOLDER
    from arbora.access.bypass_approvals import BypassApprovals, remind
    from arbora.api.domain.fleet.approval_notifier import notify_each
    from arbora.api.ops.approval_ports import ProcessKeyValues, ProcessNumbers
    from arbora.messaging.service import ReachNotifier

    bypass = BypassApprovals(BYPASS_FOLDER, authority)

    def numbers(tenant: str) -> ProcessNumbers:
        return ProcessNumbers(ProcessKeyValues(runtime, graph, tenant).send)

    def send(person: str, text: str) -> bool:
        return notify_each(ReachNotifier(), [person], text) > 0

    async def reminder() -> None:
        await remind(bypass, numbers, send, int(time.time() * 1000))

    runner = (bindings or {}).get("outbox_runner")
    if runner is not None:
        runner.also = reminder
    return bypass


def _with_approval_check(
    services: Any,
    authority: Any,
    client: Any,
    *,
    runtime: Any,
    graph: str,
    action_policies: Any,
    process_session: Any,
    bypass: Any = None,
) -> Any:
    """``services`` and the action policy, both judged by the one approval check."""
    from arbora.api.invoke.plan import PLAN_LEASE_KIND
    from arbora.api.ops.approval_host import with_approvals
    from arbora.api.ops.approval_ports import ExpectedGrants
    from arbora.mcp_server.action_approval_binding import bind_action_approvals
    from arbora.mcp_server.served_engine import _ambient_session

    services = with_approvals(
        services,
        authority,
        leases=client.control_leases,
        runs=client.work_items,
        plan_lease_kind=PLAN_LEASE_KIND,
        expected=lambda tenant: ExpectedGrants.of(runtime, graph, tenant),
        bypass=bypass,
    )
    bind_action_approvals(
        action_policies,
        services.approvals,
        leases=client.control_leases,
        session=lambda: _ambient_session(process_session),
        runtime=runtime,
        graph=graph,
    )
    return services


def _take_identity_broker(bindings: Any) -> tuple[Any, Any]:
    """The broker the host serves its A2A door with, and the bindings without it.

    The boot proves that object and not one of its own, and no operation sees it.
    """
    if bindings is None:
        return None, None
    rest = {k: v for k, v in bindings.items() if k != "identity_broker"}
    return bindings.get("identity_broker"), rest


async def _report_sign_in(
    config: Any, broker: Any, admin: Any, connect: Any, claims: Any
) -> None:
    """Where people sign in, say at the start when nobody can."""
    from arbora.identity.ports import report_broker_entry

    if broker is not None:
        await report_broker_entry(broker, admin, connect, claims)


def _with_identity(
    bindings: Mapping[str, Any] | None, graph: str, cutoffs: Any
) -> Mapping[str, Any] | None:
    """Bind the one administration port (ARBORA-IDENTITY-R018.1)."""
    from arbora.identity.ports import (
        ending_tokens,
        engine_identity_admin,
    )

    if bindings is None:
        return None
    admin = ending_tokens(
        bindings.get("identity_admin") or engine_identity_admin(graph),
        cutoffs,
    )
    return {**bindings, "identity_admin": admin}


def _process_cutoffs(
    pool: Any,
    graph: str,
    connect_context: Callable[[str], Any],
    session: Callable[[], Any],
) -> Any:
    """The one reader and writer of people's token times in this host (R055)."""
    from arbora.identity.ports import token_cutoffs

    return token_cutoffs(
        lambda: pool.connected_client(connect_context(session().tenant), graph),
        graph,
        lambda: connect_context(session().tenant).to_claims(),
    )


def _bind_people(
    config: Any,
    broker: Any,
    connect: Any,
    graph: str,
    session: Callable[[], Any],
    cutoffs: Any,
) -> None:
    """Beside an identity provider, people come from the engine's directory."""
    from arbora.identity.ports import bind_people, check_sign_in_settings

    if broker is None or not config.auth_jwt_issuer:
        return
    check_sign_in_settings(config)
    bind_people(
        config,
        broker,
        connect=connect,
        graph=graph,
        tenant=lambda: session().tenant,
        cutoffs=cutoffs,
    )


def _with_plan_sign_in(
    bindings: Mapping[str, Any] | None,
    config: Any,
    broker: Any,
    connect: Any,
    graph: str,
) -> Mapping[str, Any] | None:
    """Beside an identity provider a person confirms a held plan by signing in again."""
    from arbora.api.http.console_confirm import PLAN_SIGN_IN
    from arbora.identity.ports import plan_sign_in

    if bindings is None or broker is None or not config.auth_jwt_issuer:
        return bindings
    build = plan_sign_in(config, broker, connect=connect, graph=graph)
    return {**bindings, PLAN_SIGN_IN: build}


def compose_served_invocation(
    *,
    keys: JwksCache,
    pool: Any,
    graph: str,
    process_session: Callable[[], Any],
    action_policies: ActionPolicies,
    policy_mode: str = "none",
    plan_seal_key: bytes | None = None,
    bindings: Mapping[str, Any] | None = None,
    fleet_effect: Any = None,
    task_plan_config: Any = None,
    browser_boundary_factory: BrowserBoundaryFactory | None = None,
    promotion_ci_tool: Mapping[str, str] | None = None,
    scim_store: Any = None,
    directory_factory: Callable[[], Any] | None = None,
    scheduler_clock: Any = None,
    config: RuntimeConfig,
) -> Any:
    """One admitted :class:`HostedInvocation` over the served EG pool."""
    from arbora.api.http.auth import (
        AmbientHTTPAuthenticator,
        verified_bearer_session_for_request,
    )
    from arbora.api.invoke.bootstrap import (
        build_invoke_services,
        build_operation_runtime,
        build_service_claims,
    )
    from arbora.api.invoke.pipeline_services import EXTERNAL_EFFECT_OPERATIONS
    from arbora.api.invoke.plan import PLAN_LEASE_KIND, EgPlanStore
    from arbora.api.ops.registry_factory import served_registry
    from arbora.api.policy.eunomia import PolicyGate
    from arbora.epistemic import ClientContext
    from arbora.mcp_server.hosted_invocation import HostedInvocation

    def session() -> Any:
        current = process_session()
        if current is None:
            raise RuntimeError("the process graph authority is not minted")
        return current

    def connect_context(tenant: str) -> Any:
        current = session()
        return ClientContext.from_actor(
            current.actor,
            tenant=tenant,
            audience=current.audience,
            scopes=current.scopes,
            policy_version=current.policy_version,
        )

    minted = session()
    bindings = _with_host_config(bindings, config)
    bindings = _with_host_owned_state(bindings)
    bindings = _with_ingest_runner(bindings, pool, graph, session)
    bindings = _with_fleet_source_executor(bindings, pool, graph, process_session)
    bindings = _with_nl_federation_planner(bindings)
    bindings = _with_projection_reader(bindings)
    bindings = _with_tenant_graph_store(bindings)
    bindings = _with_connector_sources(bindings)
    bindings = _with_operation_ports(
        _with_delivery_ports(_with_city_ports(_with_world_port(bindings)))
    )
    bindings = _with_provisioning_ports(bindings)
    from arbora.api.invoke.eg_audit import EgAuditAdapter, ProcessAudit

    async def audit_client(tenant: str) -> Any:
        return await pool.connected_client(connect_context(tenant), graph)

    process_audit = ProcessAudit(
        audit_client, lambda tenant: connect_context(tenant).to_claims()
    )
    bindings = _with_operator_audit(bindings, process_audit)
    bindings = _with_ops_admin(bindings, config)
    bindings = _with_federation_sources(bindings)
    bindings = _with_security_evaluation(bindings)
    bindings = _with_host_adapters(bindings)
    bindings = _with_retriever(bindings)
    bindings, publications = _with_startup_publications(
        bindings, pool, graph, connect_context, session, action_policies
    )
    process_startup: Callable[[], Coroutine[Any, Any, Any]] | None = None
    # A runner that owns a thread (and so its own event loop) starts after every
    # awaited start-up step: one loop drives the engine client at a time
    # (ARBORA-HOST-R042).
    thread_starters: list[Callable[[], Coroutine[Any, Any, Any]]] = []
    if bindings is not None:
        bindings, outbox_startup = _with_approval_notices(
            bindings, pool, graph, connect_context, session
        )
        thread_starters.append(outbox_startup)
        bindings = _with_finance_import_ports(bindings)
        bindings = _with_finance_schedule_host(
            bindings, pool, graph, connect_context, session
        )
        bindings = _with_finance_change_ports(
            bindings, pool, graph, connect_context, session
        )
        bindings, loop_startup = _with_loop_worker(
            bindings, pool, graph, connect_context, session
        )
        if loop_startup is not None:
            thread_starters.append(loop_startup)
        bindings, capacity_startup = _with_capacity(
            bindings, pool, graph, connect_context, session, config
        )
        process_startup = _chained_startup(process_startup, capacity_startup)
        bindings, drain_startup = _with_observer_drain(
            bindings, pool, graph, connect_context, session
        )
        process_startup = _chained_startup(process_startup, drain_startup)
    from arbora.identity.ports import (
        check_identity_broker,
        check_registered_provider,
        engine_identity_admin,
    )

    cutoffs = _process_cutoffs(pool, graph, connect_context, session)
    broker, bindings = _take_identity_broker(bindings)
    if broker is not None or config.auth_jwt_issuer:
        # The broker is a distinct principal holding exactly identity:authenticate; with
        # an external identity provider it is required. A missing, process-equal or
        # over-scoped credential refuses the boot.
        async def process_client() -> Any:
            return await pool.connected_client(connect_context(session().tenant), graph)

        def process_claims() -> Any:
            return connect_context(session().tenant).to_claims()

        _bind_people(config, broker, process_client, graph, session, cutoffs)
        bindings = _with_plan_sign_in(bindings, config, broker, process_client, graph)

        async def broker_startup() -> None:
            await check_identity_broker(broker, external=bool(config.auth_jwt_issuer))
            admin = engine_identity_admin(graph)
            await check_registered_provider(
                config, admin, process_client, process_claims
            )
            await _report_sign_in(
                config,
                broker,
                engine_identity_admin(graph),
                lambda: pool.connected_client(connect_context(session().tenant), graph),
                lambda: connect_context(session().tenant).to_claims(),
            )

        process_startup = _chained_startup(process_startup, broker_startup)
    if (
        bindings is not None
        and task_plan_config is not None
        and "task_plan_config" not in bindings
    ):
        # Native plan publication reuses the existing verified runtime path;
        # the config is trusted composition data, never request metadata.
        bindings = {**bindings, "task_plan_config": task_plan_config}
    if bindings is not None and "task_plan_work_engine" not in bindings:
        # ``agents.plan_run`` attaches to the same engine-owned WorkItem
        # authority used by A2A.  The adapter assigns the opaque item id and
        # owns submit/claim/fence transitions; plan-run never accepts a caller
        # selected native id or synthesizes a lease.
        from arbora.mcp_server.served_engine import ServedEngine

        bindings = {
            **bindings,
            "task_plan_work_engine": ServedEngine(pool, process_session),
        }
    bindings = _with_scale_ports(bindings)
    bindings = _with_usecase_runs(bindings)
    if bindings is not None and "media_ref_store" not in bindings:
        # ARBORA-A2A-R001.5.5: uploaded image bytes live in the engine, never here.
        from arbora.api.domain.a2a.media_refs import SessionMediaRefStore
        from arbora.mcp_server.served_engine import ServedEngine as _Engine

        bindings = {
            **bindings,
            "media_ref_store": SessionMediaRefStore(
                lambda: _Engine(pool), config=config
            ),
        }
    bindings = _with_a2a_peer_transport(bindings)
    bindings = _with_a2a_fork(bindings)
    bindings = _with_workstream_tools(bindings)
    bindings = _with_finance_read_port(bindings)
    bindings = _with_market_compute_port(bindings)
    bindings = _with_meeting_summarizer(bindings)
    bindings = _with_identity(bindings, graph, cutoffs)
    if (
        bindings is not None
        and promotion_ci_tool is not None
        and "promotion_ci_tool" not in bindings
    ):
        # ARBORA-PROMOTE: the one governed pipeline read a promotion confirms.
        bindings = {"promotion_ci_tool": dict(promotion_ci_tool), **bindings}
    step_invoke = None
    if bindings is not None and "plan_step_invoke" not in bindings:
        from arbora.api.ops.plans import LateStepInvoke

        step_invoke = LateStepInvoke()
        bindings = {**bindings, "plan_step_invoke": step_invoke}

    async def service_client() -> Any:
        return await pool.connected_client(connect_context(session().tenant), graph)

    def bind_process() -> Any:
        return pool.bind(connect_context(session().tenant), graph)

    from arbora.mcp_server.approval_proofs import with_approval_proofs

    bindings, late_approvals = with_approval_proofs(
        bindings, config, PoolLeases(bind_process)
    )
    service_claims = build_service_claims(
        lambda: session().actor,
        audience=str(minted.audience),
        policy_version=str(minted.policy_version),
    )
    runtime = build_operation_runtime(
        pool=pool,
        graph=graph,
        connect_context=connect_context,
        service_scopes=frozenset(minted.scopes),
        service_principal=str(minted.actor.actor_id),
        service_claims=service_claims,
        check_access=_delegated_subject_check(pool, graph, connect_context, session),
        bindings=bindings,
    )
    # ARBORA-IDENTITY-R011.2.4, R010.2.3.2: the SCIM routes and the directory sync job
    # make their engine ``Identity`` requests as the host service identity of this tenant.
    identity_port = _identity_port(bindings, runtime, service_claims, session)

    registry = served_registry()
    changes: dict[str, Any] = {"schema_validate": validate_provider_schema}
    if registry.get("fleet.call") is not None:
        if fleet_effect is None:
            raise ValueError("fleet.call needs the governed fleet gateway effect")
        changes["fleet_effect"] = fleet_effect
    # Every external effect, and every plan-gated one, is reserved and recorded
    # in EG before dispatch: one coordinator settles a confirmed replay.
    from arbora.api.domain.mcp_server.effect_journal import EgEffectJournal
    from arbora.api.invoke.open_calls import OpenCalls, connectors_of
    from arbora.semantic_provisioning import CONTROL_GRAPH

    async def control_client() -> Any:
        # EG holds WorkItems on the tenant's control graph.
        return await pool.connected_client(
            connect_context(session().tenant), CONTROL_GRAPH
        )

    def journal_claims() -> Mapping[str, Any]:
        return connect_context(session().tenant).to_claims()

    named = connectors_of(_fleet_declarations(bindings))
    changes["effects"] = EgEffectJournal(
        control_client, claims=journal_claims, connector_of=named
    )
    # An alert send is an external effect too: the same journal holds it
    # at most once per idempotency key (ARBORA-MESSAGING-R008).
    # Awaited attended proposals share that owner; replay never sends a
    # second browser prompt or repeats a human-approved execution.
    # The served pin and unpin writes (ARBORA-FLEET-R059.4) share the
    # owner as well: one session load and one durable record per
    # idempotency key. A SPARQL update or graph-store write from the
    # protocol endpoint (ARBORA-OPS-R857.1) is one engine mutation batch,
    # held at most once per key by the same journal.
    changes["external_effect_operations"] = frozenset(
        op_id for op_id in EXTERNAL_EFFECT_OPERATIONS if registry.get(op_id) is not None
    )

    from .process_send import process_sender

    ask_engine = process_sender(pool, connect_context, graph)

    async def gate_send(method: str, params: dict[str, Any], tenant: str) -> Any:
        """The engine as the service identity: gate, verdict and routing questions."""
        from arbora.api.ops.engine_calls import decode

        return decode(await ask_engine(method, params, tenant))

    # ARBORA-IDENTITY-R019.3: the resource gate asks the engine for each decision, behind
    # the capability guard (PIN-LAG); a pinned release without the method refuses.
    from arbora.access.host_ports import resource_gate_for_host

    changes.setdefault(
        "resource_gate",
        resource_gate_for_host(gate_send, declarations=_fleet_declarations(bindings)),
    )

    from arbora.api.task_plan_schema import published_pin
    from arbora.security.session import current_session

    def confirm_principal() -> str:
        # The engine sees the host's service identity: the record's receipt names it.
        return str(session().actor.actor_id)

    def tenant_pin(tenant: str) -> Any:
        return published_pin((bindings or {}).get("task_plan_schema_pins"), tenant)

    from arbora.api.invoke.autonomy import served_autonomy

    # ARBORA-OPS-R867: every non-read effect asks the engine autonomy verdict first.
    changes.update(
        served_autonomy(
            gate_send, feature_schema=tenant_pin, principal=confirm_principal
        )
    )
    from arbora.api.ops.approval_ports import ExpectedGrants

    leases = _LeaseClient(PoolLeases(bind_process), PoolRuns(pool, connect_context))
    authority = _approval_authority(
        config, bindings, runtime, service_claims, graph, key=plan_seal_key
    )
    bypass = _bypass_of(authority, bindings, runtime, graph)
    seeds = TenantSeeds(gate_send, registry)
    services = build_invoke_services(
        gate_send=gate_send,
        seeds=seeds,
        registry=registry,
        runtime=runtime,
        plans=leases.store(
            EgPlanStore,
            lease_kind=PLAN_LEASE_KIND,
            seal_key=plan_seal_key,
            authority=authority,
            expected=lambda tenant: ExpectedGrants.of(runtime, graph, tenant),
            bypass=bypass,
            open_calls=OpenCalls(control_client, journal_claims, named),
        ),
        policy_gate=PolicyGate(policy_mode),
        process_audit=process_audit,
        config=config,
        admission_sources=_admission_sources(bindings),
        **changes,
    )
    services = _with_approval_check(
        services,
        authority,
        leases,
        runtime=runtime,
        graph=graph,
        action_policies=action_policies,
        process_session=process_session,
        bypass=bypass,
    )
    _bind_late_doors(
        services,
        step_invoke,
        (bindings or {}).get("finance_paper_door"),
        late_approvals,
    )
    from arbora.a2a.chain_composition import compose_approval_chain
    from arbora.a2a.engine_decide import build_ask_decide

    approval_chain = compose_approval_chain(
        ask_decide=build_ask_decide(
            gate_send,
            graph=graph,
            feature_schema=tenant_pin,
            principal=confirm_principal,
        ),
        leases=_LeaseClient(PoolLeases(bind_process)),
        as_process=bind_process,
        graph=graph,
        tenant=minted.tenant,
        audit_adapter=EgAuditAdapter(process_audit),
        current_session=current_session,
    )
    from arbora.mcp_server.process_identity import process_identity_startup

    # The process writes every governance record as itself; the engine takes those from
    # a System identity only, so a deployment that does not hold one refuses here, not at
    # the first approval (ARBORA-OPS-R918.10).
    process_startup = _chained_startup(
        process_startup,
        process_identity_startup(
            bind_process,
            str(minted.actor.actor_id),
            anonymous=config.arbora_auth_mode == "none",
            scopes=minted.scopes,
        ),
    )
    for starter in thread_starters:
        process_startup = _chained_startup(process_startup, starter)

    if services.hooks:
        # ARBORA-OPS-R009.7: a hook runs through ``invoke`` as the host service
        # principal; the tenant is the one the host session serves.
        from arbora.api.invoke.hooks import host_hook_invoker
        from arbora.api.mcp.caller import caller_from_session

        def hook_caller(tenant: str, request_id: str) -> Any:
            caller = caller_from_session(
                session(), credential_kind="service", request_id=request_id
            )
            if caller.tenant != tenant:
                raise PermissionError("hook runs only for the host tenant")
            return caller

        services.hooks.bind(host_hook_invoker(services, hook_caller))
    health_probes = _publication_probes(bindings, publications)
    # A fresh store holds no approval rule, so every destructive, admin and money plan
    # would refuse for ever: the defaults go in once arbora serves (ARBORA-HOST-R051.3).
    health_probes["approval_seed"] = add_approval_rules(
        publications,
        seeds,
        lambda: str(session().tenant),
        services.approvals,
        partial(_bound_to_process, session),
    )
    outbox_runner = (bindings or {}).get("outbox_runner")
    if outbox_runner is not None:
        health_probes["outbox_consumers"] = outbox_runner.probe
    invocation = HostedInvocation(
        fork_port=_fork_port(bindings),
        services=services,
        approval_chain=approval_chain,
        engine_send=gate_send,
        decision_feature_schema=tenant_pin,
        ranking_feature_schema=_rank_schema_lookup(bindings),
        decision_principal=confirm_principal,
        decision_tenant=lambda: str(session().tenant),
        decision_graph=graph,
        task_plan_config=task_plan_config,
        process_startup=process_startup,
        health_probes=health_probes,
        publication_waits=publications.waits_for,
        start=publications.start,
        signed_ingress=_scm_ingress(bind_process, graph),
        background_services=publications.services()
        + _background_services(
            services,
            runtime,
            graph,
            session,
            health_probes,
            identity_port=identity_port,
            directory_factory=directory_factory,
            clock=scheduler_clock,
        ),
        scim_ports=_scim_ports(identity_port, scim_store),
        decide_ask=build_ask_decide(
            gate_send,
            graph=graph,
            feature_schema=tenant_pin,
            principal=confirm_principal,
        ),
        authenticator=AmbientHTTPAuthenticator(
            session_for_request=partial(verified_bearer_session_for_request, keys),
            **web_page(config),
        ),
    )

    from dataclasses import replace

    if browser_boundary_factory is None:
        if config.enable_web_ui and config.webui_auth_mode == "eg":
            raise RuntimeError("EG browser requires the process-root identity factory")
        return invocation

    boundary = browser_boundary_factory(
        invocation,
        service_client,
        graph=graph,
        tenant=minted.tenant,
    )
    return replace(invocation, browser_boundary=boundary)


class _LeaseClient:
    """The ``client`` shape ``EgPlanStore`` reads: ``control_leases`` and the runs."""

    def __init__(self, leases: PoolLeases, runs: PoolRuns | None = None) -> None:
        self.control_leases, self.work_items = leases, runs

    def store(self, factory: Any, **kwargs: Any) -> Any:
        return factory(self, **kwargs)


def _plan_seal_key() -> bytes:
    """The key that seals the arguments of a plan that a person confirms.

    Without the setting the process makes its own. The review of such a plan then ends
    with the process, and the person starts it again. Several processes share the reviews,
    so with ``ARBORA_REPLICAS`` above one the start needs the setting.
    """
    raw_key = str(read_env("ARBORA_PLAN_SEAL_KEY_HEX") or "").strip()
    return _shared_seal_key(raw_key) if raw_key else _own_seal_key()


def _shared_seal_key(raw_key: str) -> bytes:
    if re.fullmatch(r"[0-9a-fA-F]{64}", raw_key) is None:
        raise ValueError("ARBORA_PLAN_SEAL_KEY_HEX must be 64 hexadecimal digits")
    return bytes.fromhex(raw_key)


def _own_seal_key() -> bytes:
    if int(read_env("ARBORA_REPLICAS") or 1) > 1:
        raise ValueError(
            "ARBORA_REPLICAS is above 1, so every arbora process needs the same "
            "ARBORA_PLAN_SEAL_KEY_HEX (64 hexadecimal digits)"
        )
    return secrets.token_bytes(32)


def served_invocation_from_settings(
    *,
    keys: JwksCache,
    process_session: Callable[[], Any],
    engine_pool: Callable[[], Any],
    action_policies: ActionPolicies,
    bindings: Mapping[str, Any],
    fleet_effect: Any,
    browser_boundary_factory: BrowserBoundaryFactory | None = None,
    config: RuntimeConfig,
) -> Any:
    """The served invocation from the deployment settings."""
    from arbora.mcp_server.task_plan import configured_task_plan

    task_plan_config = configured_task_plan(config)
    # The host's one pool: startup composition reads EG through it too.
    pool = engine_pool()
    return compose_served_invocation(
        keys=keys,
        pool=pool,
        # Callers are admitted only on the process authority's own graph (the
        # tenant graph minted with the session) unless a deployment pins one.
        graph=str(read_env("ARBORA_GRAPH") or "").strip()
        or str(process_session().graph),
        process_session=process_session,
        action_policies=action_policies,
        policy_mode=str(read_env("EUNOMIA_MODE") or "none"),
        plan_seal_key=_plan_seal_key(),
        bindings=bindings,
        fleet_effect=fleet_effect,
        task_plan_config=task_plan_config,
        browser_boundary_factory=browser_boundary_factory,
        promotion_ci_tool=_promotion_ci_tool(),
        config=config,
    )


def _promotion_ci_tool() -> dict[str, str] | None:
    """The configured promotion pipeline read, or ``None`` when unset."""
    server = str(read_env("ARBORA_PROMOTION_CI_SERVER") or "").strip()
    tool = str(read_env("ARBORA_PROMOTION_CI_TOOL") or "").strip()
    return {"server": server, "tool": tool} if server and tool else None


def _admission_sources(bindings: Any) -> tuple[Any, Any]:
    """The catalog-backed ``(grants, declarations)``; ``(None, None)`` with no gateway.

    Without a gateway a workflow binding fails closed (``no grant source``).
    """
    gateway = (bindings or {}).get("fleet_gateway")
    if gateway is None:
        return None, None
    from arbora.fleet.admission_sources import CatalogAdmissionSources

    sources = CatalogAdmissionSources(gateway)
    return sources.grants, sources.declarations
