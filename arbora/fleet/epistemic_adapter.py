"""Generated medulla adapter for the Arbora fleet catalog."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager
from types import MappingProxyType
from typing import Any, cast

from medulla.generated.agent_component import (
    AgentComponentContentRequest,
    AgentComponentEntry,
    AgentComponentKind,
    AgentComponentOpCurrent,
    AgentComponentSearchRequest,
    ComponentProvenanceMcpServer,
)
from medulla.generated.cluster import send_list_registered_servers
from medulla.generated.storage import (
    send_agent_component_content,
    send_agent_component_current,
    send_agent_component_search,
)

from arbora.api.domain.fleet.catalog_reader import (
    COMMONS_GRAPH,
    COMPONENT_CONTENT_SOURCE,
    COMPONENT_CURRENT_SOURCE,
    COMPONENT_SEARCH_SOURCE,
    SERVER_QUERY_SOURCE,
    ComponentContent,
    ComponentKind,
    ComponentLifecycle,
    ComponentPage,
    ComponentPin,
    ComponentRecord,
    ComponentSearchRequest,
    CurrentComponent,
    ReadContext,
    ReadReceipt,
    ServerPage,
    ServerRegistration,
)
from arbora.api.domain.fleet.mcp_resource_reconciliation import receipt_from_engine
from arbora.pin_lag.unavailable import PinLagUnavailable

_KINDS = MappingProxyType(
    {
        "mcp_server": AgentComponentKind.MCP_SERVER,
        "tool": AgentComponentKind.TOOL,
        "skill": AgentComponentKind.SKILL,
        "mcp_prompt": AgentComponentKind.MCP_PROMPT,
        "mcp_resource": AgentComponentKind.MCP_RESOURCE,
    }
)


GraphBinder = Callable[[str], AbstractContextManager[object]]


def _search_filters(request: ComponentSearchRequest) -> dict[str, str]:
    """The server and name filters of a search, once the engine serves them (R073)."""
    wanted = {
        "server_name": request.server_name,
        "upstream_name": request.upstream_name,
    }
    named = {key: value for key, value in wanted.items() if value}
    if named:
        from arbora.pin_lag.medulla import require_component_search_filters

        require_component_search_filters()
    return named


class GeneratedFleetCatalogPort:
    """Translate generated EG results into the Arbora read-domain port.

    ``tenant_client`` and ``commons_client`` are non-owning, request-context
    routed views supplied by the process engine, fixed to ``tenant_graph`` and
    ``__commons__``. ``bind_graph`` narrows the caller's verified session to a
    view's graph for one read, because a fixed view refuses any session that
    targets another graph. No identity, token, client, or graph selection is
    discovered here.
    """

    def __init__(
        self,
        *,
        tenant_client: Any,
        commons_client: Any,
        context: ReadContext,
        tenant_graph: str,
        bind_graph: GraphBinder,
    ) -> None:
        if not tenant_graph:
            raise ValueError("fleet catalog requires the verified tenant graph")
        self._tenant = tenant_client
        self._commons = commons_client
        self._context = context
        self._tenant_graph = tenant_graph
        self._bind_graph = bind_graph

    async def read_context(self) -> ReadContext:
        return self._context

    def _receipt(self, source: str, graph: str) -> ReadReceipt:
        # AgentComponent reads are TENANT-scoped authority (the reader verifies
        # receipts against the verified tenant), even though their transport
        # targets the session's tenant graph; registry reads name __commons__.
        return ReadReceipt(context=self._context, source=source, graph=graph)

    async def query_registered_servers(
        self, graph: str, limit: int, cursor: Any | None, /
    ) -> ServerPage:
        if graph != COMMONS_GRAPH:
            raise ValueError("server registry reads must target __commons__")
        # Through the generated sender on the commons VIEW, never its
        # `server_registry` namespace: a namespace is bound to the view's base
        # client, so it would bypass the view's session-routed, verified
        # transport and be refused as unauthenticated.
        request: dict[str, Any] = {"limit": limit}
        if cursor is not None:
            request["cursor"] = cursor.model_dump(mode="json")
        with self._bind_graph(COMMONS_GRAPH):
            page = await send_list_registered_servers(
                self._commons, {"request": request}, COMMONS_GRAPH
            )
        entries = tuple(self._server(row) for row in page.entries)
        return ServerPage(
            entries=entries,
            next_cursor=page.next_cursor,
            observed_at_ms=page.observed_at_ms,
            total_live=page.total_live,
            registry_revision=page.registry_revision,
            # EG's Digest256 is bare hex on the wire; the catalog reader's
            # receipts carry the algorithm-qualified form.
            registry_digest=_qualified_digest(str(page.registry_digest)),
            receipt=self._receipt(SERVER_QUERY_SOURCE, COMMONS_GRAPH),
        )

    async def search_components(
        self, request: ComponentSearchRequest, /
    ) -> ComponentPage:
        if request.tenant_id != self._context.tenant_id:
            raise ValueError("component search crossed the verified tenant")
        with self._bind_graph(self._tenant_graph):
            page = await send_agent_component_search(
                self._tenant,
                AgentComponentSearchRequest(
                    tenant_id=request.tenant_id,
                    kinds=[_KINDS[kind] for kind in request.kinds],
                    limit=request.limit,
                    cursor=request.cursor,
                ),
                self._tenant_graph,
            )
        return ComponentPage(
            entries=tuple(self._component(entry) for entry in page.entries),
            next_cursor=page.next_cursor,
            receipt=self._receipt(COMPONENT_SEARCH_SOURCE, self._context.tenant_id),
        )

    async def current_component(
        self, *, tenant_id: str, component_id: str
    ) -> CurrentComponent:
        if tenant_id != self._context.tenant_id:
            raise ValueError("component current read crossed the verified tenant")
        with self._bind_graph(self._tenant_graph):
            result = await send_agent_component_current(
                self._tenant,
                AgentComponentOpCurrent(
                    op="current", tenant_id=tenant_id, component_id=component_id
                ),
                self._tenant_graph,
            )
        entry = None if result is None else self._component(result)
        return CurrentComponent(
            entry=entry,
            receipt=self._receipt(COMPONENT_CURRENT_SOURCE, self._context.tenant_id),
        )

    async def component_content(
        self, *, tenant_id: str, component_id: str, entry_revision: int
    ) -> ComponentContent:
        if tenant_id != self._context.tenant_id:
            raise ValueError("component content read crossed the verified tenant")
        with self._bind_graph(self._tenant_graph):
            result = await send_agent_component_content(
                self._tenant,
                AgentComponentContentRequest(
                    tenant_id=tenant_id,
                    component_id=component_id,
                    entry_revision=entry_revision,
                ),
                self._tenant_graph,
            )
        return ComponentContent(
            component_id=result.component_id,
            entry_revision=result.entry_revision,
            definition_digest=result.definition_digest,
            content_digest=result.content_digest,
            media_type=result.media_type,
            body=result.body,
            receipt=self._receipt(COMPONENT_CONTENT_SOURCE, self._context.tenant_id),
        )

    async def reconciliation_receipt(self) -> Any:
        """The engine's catalog reconciliation receipt for the verified tenant.

        PIN-LAG: a pinned engine without ``ConnectorPack.catalog_reconciliation_receipt``
        refuses ``UNAVAILABLE`` naming it; nothing fabricates a receipt.
        """
        try:
            _connector_pack = __import__(
                "medulla.generated.connector_pack", fromlist=["McpCatalogReconciliationReceiptRequest"]
            )
            McpCatalogReconciliationReceiptRequest = _connector_pack.McpCatalogReconciliationReceiptRequest  # noqa: E501 - dynamically generated module
            _storage = __import__(
                "medulla.generated.storage", fromlist=["send_connector_pack_catalog_reconciliation_receipt"]
            )
            send_connector_pack_catalog_reconciliation_receipt = _storage.send_connector_pack_catalog_reconciliation_receipt  # noqa: E501 - dynamically generated module
        except ImportError as exc:
            raise PinLagUnavailable(
                "ConnectorPack.catalog_reconciliation_receipt"
            ) from exc
        with self._bind_graph(self._tenant_graph):
            wire = await send_connector_pack_catalog_reconciliation_receipt(
                self._tenant,
                McpCatalogReconciliationReceiptRequest(
                    tenant_id=self._context.tenant_id
                ),
                self._tenant_graph,
            )
        return receipt_from_engine(wire)

    @staticmethod
    def _server(row: Any) -> ServerRegistration:
        resources = row.resources
        if not isinstance(resources, Mapping) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in resources.items()
        ):
            raise RuntimeError("registered-server resources are not string metadata")
        return ServerRegistration(
            server_id=f"srv:{row.name}",
            name=row.name,
            url=row.url,
            resources=tuple(sorted(resources.items())),
            registered_at_ms=row.registered_at_ms,
            last_heartbeat_ms=row.last_heartbeat_ms,
            lease_expires_at_ms=row.lease_expires_at_ms,
        )

    @staticmethod
    def _component(entry: AgentComponentEntry) -> ComponentRecord:
        kind = entry.kind.value
        if kind not in _KINDS:
            raise RuntimeError("EG returned an unrequested fleet component kind")
        connector = (entry.attributes or {}).get("pack.connector")
        if not connector:
            raise RuntimeError("pack-owned fleet component lacks connector identity")
        provenance = entry.provenance
        if isinstance(provenance, ComponentProvenanceMcpServer):
            upstream_name = provenance.upstream_name
            pin = ComponentPin(
                component_id=provenance.server.component_id,
                kind="mcp_server",
                definition_digest=provenance.server.definition_digest,
            )
        else:
            upstream_name = connector
            pin = None
        return ComponentRecord(
            component_id=entry.component_id,
            kind=cast(ComponentKind, kind),
            server_name=connector,
            upstream_name=upstream_name,
            summary=entry.summary,
            tenant_id=entry.tenant_id,
            entry_revision=entry.entry_revision,
            definition_digest=entry.definition_digest,
            content_digest=entry.content_digest,
            lifecycle=ComponentLifecycle(entry.lifecycle.value),
            provenance_server=pin,
            tool_hints=_tool_hints(getattr(entry, "facts", None)),
        )


__all__ = ["GeneratedFleetCatalogPort"]


#: Engine tool-fact fields and the MCP annotation names they project to.
_TOOL_HINTS = (
    ("read_only_hint", "readOnlyHint"),
    ("destructive_hint", "destructiveHint"),
    ("idempotent_hint", "idempotentHint"),
    ("open_world_hint", "openWorldHint"),
)


def _tool_hints(facts: Any) -> dict[str, bool] | None:
    """A tool component's recorded behaviour hints (ARBORA-FLEET-R072).

    The engine keeps the hints the connector pack declared in the entry's tool
    facts, so a tool's effect is classified from the graph, not only from a
    live probe. Facts of any other kind yield ``None``.
    """
    if getattr(facts, "facts", None) != "tool":
        return None
    hints = {
        name: value
        for field_name, name in _TOOL_HINTS
        if isinstance(value := getattr(facts, field_name, None), bool)
    }
    return hints or None


def _qualified_digest(value: str) -> str:
    return value if value.startswith("sha256:") else f"sha256:{value}"
