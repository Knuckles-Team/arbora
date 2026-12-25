"""Generated medulla adapter for the Arbora fleet catalog."""

from __future__ import annotations

import asyncio
import itertools
from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractContextManager
from types import MappingProxyType
from typing import Any, cast

import msgpack
from medulla.generated.agent_component import (
    AgentComponentContentRequest,
    AgentComponentEntry,
    AgentComponentKind,
    AgentComponentOpCurrent,
    AgentComponentSearchRequest,
    ComponentProvenanceMcpServer,
    ComponentProvenanceNative,
)
from medulla.generated.cluster import send_list_registered_servers
from medulla.generated.graph import (
    decode_get_node_properties_batch,
    send_get_node_properties_batch,
)
from medulla.generated.storage import (
    decode_kv_cas,
    decode_kv_get,
    send_agent_component_content,
    send_agent_component_current,
    send_agent_component_search,
    send_kv_cas,
    send_kv_get,
    send_kv_put,
)

from arbora.api.domain.fleet.catalog_faults import FaultyRecord, SkippedComponent
from arbora.api.domain.fleet.catalog_reader import (
    COMMONS_GRAPH,
    COMPONENT_CONTENT_SOURCE,
    COMPONENT_SEARCH_SOURCE,
    SERVER_QUERY_SOURCE,
    ComponentContent,
    ComponentKind,
    ComponentLifecycle,
    ComponentPage,
    ComponentPin,
    ComponentRecord,
    ComponentSearchRequest,
    ReadContext,
    ReadReceipt,
    ServerPage,
    ServerRegistration,
)
from arbora.api.domain.fleet.kept_listing import Stored
from arbora.api.domain.fleet.mcp_resource_reconciliation import receipt_from_engine
from arbora.fleet.engine_standing import (
    Component,
    Part,
    Standing,
    component_of,
)
from arbora.fleet.pack_overview import read_row_keys
from arbora.fleet.server_registry import registration_node
from arbora.fleet.stored_bodies import BODIES_KEY, BODIES_NAMESPACE

_KINDS = MappingProxyType(
    {
        "mcp_server": AgentComponentKind.MCP_SERVER,
        "tool": AgentComponentKind.TOOL,
        "skill": AgentComponentKind.SKILL,
        "mcp_prompt": AgentComponentKind.MCP_PROMPT,
        "mcp_resource": AgentComponentKind.MCP_RESOURCE,
    }
)
#: The kinds of a pack that the engine stores as another kind of component. An id names the
#: kind of the pack; every kind that is not here has the same name in both places.
_STORED_AS = MappingProxyType(
    {
        "prompt": "mcp_prompt",
        "resource": "mcp_resource",
        "resource_template": "mcp_resource",
        "skill_file": "mcp_resource",
        "crosswalk": "mcp_resource",
        "concept_path": "mcp_resource",
        "external_schema": "mcp_resource",
        "seed_part": "mcp_resource",
        "a2a_card": "a2a_agent_card",
    }
)


#: Where the kept list lies. The key is private to the principal of arbora's service.
_LISTING = MappingProxyType({"namespace": BODIES_NAMESPACE, "key": "component-listing"})

GraphBinder = Callable[[str], AbstractContextManager[object]]


def _connector(entry: AgentComponentEntry) -> str:
    return str((entry.attributes or {}).get("pack.connector") or "")


#: The start of every id that only a pack import can write.
_PACK_ID = "mcp:"


def _pack_id(component_id: str) -> tuple[str, str, str]:
    """Connector, kind and name of ``mcp:<connector>/<kind>/<name>``; empty when not so."""
    connector, _, rest = component_id.removeprefix(_PACK_ID).partition("/")
    kind, _, name = rest.partition("/")
    return connector if kind else "", kind, name


def _own_part(entry: AgentComponentEntry) -> bool:
    """A part of an agent of arbora or of a person: no fleet record and no fault.

    It names no upstream source and carries nothing of a pack.
    """
    own = isinstance(entry.provenance, ComponentProvenanceNative)
    marked = any(name.startswith("pack.") for name in entry.attributes or {})
    in_pack = str(entry.component_id).startswith(_PACK_ID)
    return own and not marked and not in_pack


def _left_out(entry: AgentComponentEntry, reason: str) -> SkippedComponent:
    """Name a record that is not served; its id says whose it is."""
    component_id, kind = str(entry.component_id), str(entry.kind.value)
    if not component_id.startswith(_PACK_ID):
        return SkippedComponent(component_id, kind, "", reason, foreign=True)
    connector, _kind, name = _pack_id(component_id)
    return SkippedComponent(component_id, kind, connector, reason, name=name)


def _require_identity(entry: AgentComponentEntry) -> None:
    """The id, the kind and the attribute must name the same connector and kind.

    Only the id says who wrote a record: the engine keeps ``mcp:`` for the packs.
    """
    if not str(entry.component_id).startswith(_PACK_ID):
        raise FaultyRecord("not written by a connector pack")
    connector, kind, _name = _pack_id(str(entry.component_id))
    if not _connector(entry):
        raise FaultyRecord("a connector pack wrote it without its connector")
    if connector != _connector(entry):
        raise FaultyRecord("its id names another connector")
    if _STORED_AS.get(kind, kind) != entry.kind.value:
        raise FaultyRecord("its id names another kind")


def _search_filters(request: ComponentSearchRequest) -> dict[str, Any]:
    """The server and name filters of a search, once the engine serves them (R073)."""
    wanted = {
        "server_name": request.server_name,
        "upstream_name": request.upstream_name,
    }
    named = {key: value for key, value in wanted.items() if value}
    if named:
        pass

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
                    **_search_filters(request),
                ),
                self._tenant_graph,
            )
        entries, skipped = self._records(page.entries)
        return ComponentPage(
            entries=entries,
            skipped=skipped,
            next_cursor=page.next_cursor,
            receipt=self._receipt(COMPONENT_SEARCH_SOURCE, self._context.tenant_id),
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

    async def standing(self, server: str, part: Part) -> Standing:
        """What the engine holds of one part and its connector now (R101.41)."""
        with self._bind_graph(self._tenant_graph):
            held, connector, registration = await asyncio.gather(
                self._component_now(component_of(server, part)),
                self._component_now(component_of(server, ("mcp_server", server))),
                self._registration_now(server),
            )
        return Standing(held, connector, registration)

    async def _registration_now(self, server: str) -> str | None:
        """The text of the connector's registration; ``None`` when there is none."""
        node = registration_node(server)
        answer = await send_get_node_properties_batch(
            self._tenant, {"node_ids": [node]}, self._tenant_graph
        )
        for _node, packed in decode_get_node_properties_batch(answer):
            if packed is not None:
                # A record without its text is unreadable, not missing.
                return str(msgpack.unpackb(packed, raw=False).get("body_json") or "")
        return None

    async def _component_now(self, component_id: str) -> Component | None:
        entry = await send_agent_component_current(
            self._tenant,
            AgentComponentOpCurrent(
                op="current",
                tenant_id=self._context.tenant_id,
                component_id=component_id,
            ),
            self._tenant_graph,
        )
        if entry is None:
            return None
        return Component(
            entry.lifecycle.value, entry.entry_revision, self._proof(entry)
        )

    @classmethod
    def _proof(cls, entry: AgentComponentEntry) -> str:
        """What the record says about a use; empty for one that no catalog serves."""
        try:
            return cls._component(entry).proof
        except FaultyRecord:
            return ""

    async def pack_rows(self) -> dict[str, str | None]:
        """Every connector with the key of its row (ARBORA-FLEET-R067.4)."""
        with self._bind_graph(self._tenant_graph):
            return await read_row_keys(
                self._tenant, self._context.tenant_id, self._tenant_graph
            )

    async def stored_listing(self) -> Stored | None:
        with self._bind_graph(self._tenant_graph):
            entry = decode_kv_get(await send_kv_get(self._tenant, dict(_LISTING)))
        return None if entry is None else Stored(entry.version, bytes(entry.value))

    async def swap_listing(self, version: int, value: bytes) -> bool:
        """Replace the stored list if nobody did since ``version``."""
        wanted = {**_LISTING, "expected_version": version, "new": value}
        with self._bind_graph(self._tenant_graph):
            return decode_kv_cas(await send_kv_cas(self._tenant, wanted)).swapped

    async def stored_bodies(self) -> bytes | None:
        """The record of the component bodies (ARBORA-FLEET-R067.2), if there is one."""
        with self._bind_graph(self._tenant_graph):
            entry = decode_kv_get(
                await send_kv_get(
                    self._tenant, {"namespace": BODIES_NAMESPACE, "key": BODIES_KEY}
                )
            )
        return None if entry is None else bytes(entry.value)

    async def store_bodies(self, record: bytes) -> None:
        with self._bind_graph(self._tenant_graph):
            await send_kv_put(
                self._tenant,
                {"namespace": BODIES_NAMESPACE, "key": BODIES_KEY, "value": record},
            )

    async def reconciliation_receipt(self) -> Any:
        """The engine's catalog reconciliation receipt for the verified tenant."""
        from medulla.generated.connector_pack import (
            McpCatalogReconciliationReceiptRequest as request_type,
        )
        from medulla.generated.storage import (
            send_connector_pack_catalog_reconciliation_receipt,
        )

        with self._bind_graph(self._tenant_graph):
            wire = await send_connector_pack_catalog_reconciliation_receipt(
                self._tenant,
                request_type(tenant_id=self._context.tenant_id),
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

    @classmethod
    def _records(
        cls, page: Iterable[AgentComponentEntry]
    ) -> tuple[tuple[ComponentRecord, ...], tuple[SkippedComponent, ...]]:
        """The fleet records of ``page``, and those that could not be read."""
        entries: list[ComponentRecord] = []
        skipped: list[SkippedComponent] = []
        for entry in itertools.filterfalse(_own_part, page):
            try:
                _require_identity(entry)
                entries.append(cls._component(entry))
            except FaultyRecord as fault:
                skipped.append(_left_out(entry, fault.reason))
        return tuple(entries), tuple(skipped)

    @staticmethod
    def _component(entry: AgentComponentEntry) -> ComponentRecord:
        kind = entry.kind.value
        if kind not in _KINDS:
            raise FaultyRecord("the engine answered a kind that was not requested")
        connector = _connector(entry)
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
            media_type=str(
                (entry.attributes or {}).get(
                    "content.media_type", "application/octet-stream"
                )
            ),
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
    return _stricter(hints, facts) or None


def _stricter(hints: dict[str, bool], facts: Any) -> dict[str, bool]:
    """The hints without a read-only one that the recorded side effects contradict."""
    named = getattr(facts, "side_effects", None)
    named = str(getattr(named, "value", named))
    if hints.get("readOnlyHint") and named in {"workspace_write", "external_write"}:
        return {**hints, "readOnlyHint": False}
    return hints


def _qualified_digest(value: str) -> str:
    return value if value.startswith("sha256:") else f"sha256:{value}"
