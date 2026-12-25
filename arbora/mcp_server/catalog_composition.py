"""Native startup composition for EG and AU catalog read authorities."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

from arbora.api.domain.fleet.catalog_reader import (
    DeferredFleetCatalogReader,
    FleetCatalogReader,
    ReadContext,
)
from arbora.api.domain.fleet.kept_listing import KeptListing
from arbora.core.environment import read_env
from arbora.core.turns import in_turn
from arbora.fleet.catalog_sources import servers_for_scopes
from arbora.fleet.epistemic_adapter import GeneratedFleetCatalogPort, GraphBinder
from arbora.fleet.stored_bodies import StoredBodies
from arbora.fleet.tool_rows import tool_row_reader
from arbora.gateway.enhanced_catalog_api import (
    AgentCatalogReadPort,
    EnhancedCatalogAuthority,
    WorkflowCatalogReadPort,
    configure_enhanced_catalog,
)
from arbora.security.anonymous import session_context
from arbora.semantic_content import (
    required_content_connectors,
    verify_semantic_content,
)
from arbora.version import __version__

CatalogPortsFactory = Callable[
    [Any], tuple[WorkflowCatalogReadPort, AgentCatalogReadPort]
]


def _public_au_catalog_ports(
    engine: Any,
) -> tuple[WorkflowCatalogReadPort, AgentCatalogReadPort]:
    """Resolve only AU's public execution/control-plane application seam."""

    from arbora.api.contracts import catalog_read_ports

    return catalog_read_ports(engine)


#: How long one verified fleet snapshot is reused (seconds). A full read of a
#: real fleet takes about a minute, and one governed fleet.call admits its item
#: several times; a revoked component stays callable at most this long.
CATALOG_SNAPSHOT_TTL_SETTING = "ARBORA_FLEET_CATALOG_TTL_S"
DEFAULT_CATALOG_SNAPSHOT_TTL_S = 120.0


def _catalog_snapshot_ttl_s() -> float:

    raw = str(read_env(CATALOG_SNAPSHOT_TTL_SETTING, "") or "").strip()
    try:
        return max(0.0, float(raw)) if raw else DEFAULT_CATALOG_SNAPSHOT_TTL_S
    except ValueError:
        return DEFAULT_CATALOG_SNAPSHOT_TTL_S


def _use_process_session(session: Any) -> AbstractContextManager[object]:
    """Bind the Arbora process session for one read of the fleet."""

    from arbora.security.session import use_session

    return use_session(session)


def _process_graph_binder(session: Any) -> GraphBinder:
    """Bind the Arbora process session, re-targeted to one graph, for a read.

    The fleet catalog is one process-wide authority (ARBORA-FLEET-R026.2).
    Its read context names the process, its snapshot is shared by every
    caller, and caller admission is Arbora's scope check on each item. The
    engine row-level policy hides process-owned ``:Server`` registrations
    from an ordinary operator session, so a read under the caller's session
    saw no live server and served an empty catalog.
    """

    from arbora.security.session import use_session

    def bind(graph: str) -> AbstractContextManager[object]:
        return use_session(session.with_graph(graph))

    return bind


def _read_context(session: Any) -> ReadContext:
    claims = session_context(session)
    return ReadContext(
        tenant_id=str(claims["tenant"]),
        principal_id=str(claims["principal"]),
        agent_id=str(claims["agent_id"]),
        audience=str(claims["audience"]),
        policy_version=str(claims["policy_version"]),
    )


def install_catalog_authorities(
    *,
    gateway: Any,
    engine: Any,
    session: Any,
    deferred_fleet: DeferredFleetCatalogReader,
    multiplexer: Any,
    catalog_ports_factory: CatalogPortsFactory = _public_au_catalog_ports,
    bind_graph: GraphBinder | None = None,
) -> FleetCatalogReader:
    """Install every catalog authority; it reads nothing. A second call changes nothing.

    The process engine supplies non-owning, session-routed generated-client views.
    """
    if deferred_fleet.reader is not None:
        return deferred_fleet.reader
    context = _read_context(session)
    # The tenant's data graph is the verified session's graph (AU's tenant
    # graph naming), never the bare tenant id.
    tenant_graph = str(session.graph)
    compute = engine.graph_compute
    port = GeneratedFleetCatalogPort(
        tenant_client=compute.for_graph(tenant_graph).async_client,
        commons_client=compute.for_graph("__commons__").async_client,
        context=context,
        tenant_graph=tenant_graph,
        bind_graph=bind_graph or _process_graph_binder(session),
    )
    bodies = StoredBodies(
        multiplexer.fleet.bodies, fetch=port.stored_bodies, store=port.store_bodies
    )
    reader = FleetCatalogReader(
        port,
        snapshot_ttl_s=_catalog_snapshot_ttl_s(),
        bodies=bodies,
        listing=KeptListing(
            tenant=context.tenant_id,
            stamp=f"1:{__version__}",
            rows=port.pack_rows,
            fetch=port.stored_listing,
            swap=port.swap_listing,
        ),
    )
    # ARBORA-FLEET-R073.2: tool rows come from the engine once its search filters exist.
    multiplexer.bind_tool_rows(
        tool_row_reader(
            port,
            tenant_id=context.tenant_id,
            scope=lambda: _use_process_session(session),
        )
    )
    workflows, agents = catalog_ports_factory(engine)
    configure_enhanced_catalog(
        gateway,
        EnhancedCatalogAuthority(
            fleet=reader,
            workflows=workflows,
            agents=agents,
            shown=servers_for_scopes,
            fleet_scope=lambda: _use_process_session(session),
        ),
    )
    deferred_fleet.install(reader)
    return reader


async def compose_catalog_authorities(
    *,
    gateway: Any,
    engine: Any,
    session: Any,
    deferred_fleet: DeferredFleetCatalogReader,
    multiplexer: Any,
    catalog_ports_factory: CatalogPortsFactory = _public_au_catalog_ports,
    bind_graph: GraphBinder | None = None,
) -> FleetCatalogReader:
    """Install and prove every catalog authority before service readiness.

    The initial multiplexer refresh is mandatory: an unavailable or
    inconsistent EG/AU authority aborts startup and no static declaration is
    ever consulted.
    """

    bind_graph = bind_graph or _process_graph_binder(session)
    tenant_graph = str(session.graph)
    with bind_graph(tenant_graph):
        await verify_semantic_content(
            client=engine.graph_compute.for_graph(tenant_graph).async_client,
            tenant_id=_read_context(session).tenant_id,
            graph=tenant_graph,
            connectors=required_content_connectors(),
        )
    reader = install_catalog_authorities(
        gateway=gateway,
        engine=engine,
        session=session,
        deferred_fleet=deferred_fleet,
        multiplexer=multiplexer,
        catalog_ports_factory=catalog_ports_factory,
        bind_graph=bind_graph,
    )
    async with in_turn(multiplexer.fleet.catalog_turn):
        await multiplexer.refresh_engine_catalog()
    gateway.catalog_generation.set(reader.generation_status)
    gateway.catalog_state.set(lambda: multiplexer.catalog_state)
    return reader


__all__ = ["compose_catalog_authorities", "install_catalog_authorities"]
