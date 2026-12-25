"""Typed browser catalog projected from Arbora-owned authorities.

AgentComponent is authoritative for current MCP servers, tools, and skills.
The workflow and agent control-plane catalogs retain their own identities.  The
transport joins those authorities without filesystem discovery, live MCP
probing, synthetic counts, or a compatibility payload.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Iterable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import replace
from enum import StrEnum
from typing import Literal, cast

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict

from arbora.api.contracts import (
    AgentCatalogReadPort,
    AgentCatalogRecord,
    CatalogStatus,
    WorkflowCatalogReadPort,
    WorkflowCatalogRecord,
)
from arbora.api.domain.fleet.catalog_reader import (
    CatalogServer as FleetCatalogServer,
)
from arbora.api.domain.fleet.catalog_reader import (
    FleetCatalog,
    FleetCatalogReader,
)
from arbora.gateway.state import GatewayState, gateway_of
from arbora.security.session import resolve_session

CatalogEntryKind = Literal["tool", "skill", "workflow"]


class CatalogServerStatus(StrEnum):
    """Whether a catalog server has a live registration."""

    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"


class CatalogServer(BaseModel):
    """Browser projection of one verified live server registration."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    server_id: str
    name: str
    url: str
    status: CatalogServerStatus
    tool_count: int
    error: str | None = None


class CatalogEntry(BaseModel):
    """Browser projection of one catalog-owned current entry."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    name: str
    kind: CatalogEntryKind
    description: str
    status: CatalogStatus
    authority: Literal["agent_component", "workflow_catalog"]
    server_name: str | None = None
    revision: int | None = None
    definition_digest: str | None = None
    content_digest: str | None = None


class CatalogCounts(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    servers: int
    tools: int
    skills: int
    workflows: int


class EnhancedCatalog(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    source: Literal["medulla"] = "medulla"
    servers: tuple[CatalogServer, ...]
    components: tuple[CatalogEntry, ...]
    counts: CatalogCounts


class CapabilityItem(BaseModel):
    """Existing workflow-palette item shape."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str
    name: str
    kind: Literal["agent", "tool", "skill", "step", "team", "router"]
    system_prompt: str | None = None
    tools: tuple[str, ...] | None = None
    description: str | None = None


class WorkflowCapabilities(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    agents: tuple[CapabilityItem, ...]
    tools: tuple[CapabilityItem, ...]
    skills: tuple[CapabilityItem, ...]


def _project_fleet_server(
    server: FleetCatalogServer,
) -> tuple[CatalogServer, tuple[CatalogEntry, ...]]:
    provided = tuple(
        item for item in server.provides if item.entry.kind in {"tool", "skill"}
    )
    registration = server.registration
    projected_server = CatalogServer(
        server_id=(
            registration.server_id
            if registration is not None
            else f"srv:{server.component.server_name}"
        ),
        name=server.component.server_name,
        url="" if registration is None else registration.url,
        status=(
            CatalogServerStatus.UNAVAILABLE
            if registration is None
            else CatalogServerStatus.AVAILABLE
        ),
        tool_count=sum(item.entry.kind == "tool" for item in provided),
        error="live registration unavailable" if registration is None else None,
    )
    entries = tuple(
        CatalogEntry(
            id=item.entry.component_id,
            name=item.entry.upstream_name,
            kind=cast(CatalogEntryKind, item.entry.kind),
            description=item.entry.summary,
            status="active",
            authority="agent_component",
            server_name=item.entry.server_name,
            revision=item.entry.entry_revision,
            definition_digest=item.entry.definition_digest,
            content_digest=item.entry.content_digest,
        )
        for item in provided
    )
    return projected_server, entries


def _project_workflow(workflow: WorkflowCatalogRecord) -> CatalogEntry:
    return CatalogEntry(
        id=workflow.workflow_id,
        name=workflow.name,
        kind="workflow",
        description=workflow.description,
        status=workflow.status,
        authority="workflow_catalog",
        revision=workflow.revision,
        definition_digest=workflow.definition_digest,
    )


AuthorityScope = Callable[[], AbstractContextManager[object]]
#: The servers of a snapshot that a caller with these scopes may find.
ShownServers = Callable[
    [Iterable[FleetCatalogServer], frozenset[str]], Iterable[FleetCatalogServer]
]


class EnhancedCatalogAuthority:
    """Join complete, verified catalog snapshots from their owning domains.

    ``fleet_scope`` binds the process for the read of the fleet: its receipts name the
    process, and a caller's own session holds no grant on the ``__commons__`` registry.
    """

    def __init__(
        self,
        *,
        fleet: FleetCatalogReader,
        workflows: WorkflowCatalogReadPort,
        agents: AgentCatalogReadPort,
        shown: ShownServers,
        fleet_scope: AuthorityScope = nullcontext,
    ) -> None:
        self._fleet = fleet
        self._shown = shown
        self._fleet_scope = fleet_scope
        self._workflows = workflows
        self._agents = agents

    async def read(self) -> tuple[EnhancedCatalog, WorkflowCapabilities]:
        """What the caller of the request may see (ARBORA-HOST-R018).

        The fleet's rows belong to the process, so the process reads them and the
        caller's scopes decide which are shown. Workflows and agents are read as the
        caller: an agent's prompt is its owner's.
        """
        scopes = frozenset(resolve_session(required_scope="kg:read").scopes)
        with self._fleet_scope():
            fleet = await self._fleet.read(kinds=("mcp_server", "tool", "skill"))
        fleet = replace(fleet, servers=tuple(self._shown(fleet.servers, scopes)))
        workflows = tuple(await self._workflows.list_current_workflows())
        agents = tuple(await self._agents.list_authorized_agents())
        catalog = self._catalog(fleet, workflows)
        capabilities = WorkflowCapabilities(
            agents=tuple(
                CapabilityItem(
                    id=item.agent_id,
                    name=item.name,
                    kind="agent",
                    description=item.description,
                    system_prompt=item.system_prompt,
                    tools=item.tools,
                )
                for item in sorted(agents, key=lambda row: (row.name, row.agent_id))
            ),
            tools=self._capabilities(catalog, "tool"),
            skills=self._capabilities(catalog, "skill"),
        )
        return catalog, capabilities

    @staticmethod
    def _catalog(
        fleet: FleetCatalog, workflows: tuple[WorkflowCatalogRecord, ...]
    ) -> EnhancedCatalog:
        servers: list[CatalogServer] = []
        entries: list[CatalogEntry] = []
        seen_workflows: set[str] = set()
        for server in fleet.servers:
            projected_server, projected_entries = _project_fleet_server(server)
            servers.append(projected_server)
            entries.extend(projected_entries)
        for workflow in workflows:
            if workflow.workflow_id in seen_workflows:
                raise RuntimeError(
                    "workflow catalog returned a duplicate current identity"
                )
            seen_workflows.add(workflow.workflow_id)
            entries.append(_project_workflow(workflow))
        entries.sort(key=lambda item: (item.kind, item.name, item.id))
        servers.sort(key=lambda item: (item.name, item.server_id))
        return EnhancedCatalog(
            servers=tuple(servers),
            components=tuple(entries),
            counts=CatalogCounts(
                servers=len(servers),
                tools=sum(item.kind == "tool" for item in entries),
                skills=sum(item.kind == "skill" for item in entries),
                workflows=len(workflows),
            ),
        )

    @staticmethod
    def _capabilities(
        catalog: EnhancedCatalog, kind: Literal["tool", "skill"]
    ) -> tuple[CapabilityItem, ...]:
        return tuple(
            CapabilityItem(
                id=item.id,
                name=item.name,
                kind=kind,
                description=item.description,
            )
            for item in catalog.components
            if item.kind == kind and item.status == "active"
        )


CatalogReader = Callable[[], Awaitable[tuple[EnhancedCatalog, WorkflowCapabilities]]]
logger = logging.getLogger(__name__)


def configure_enhanced_catalog(
    gateway: GatewayState, authority: EnhancedCatalogAuthority
) -> None:
    """Install the authority once at the Arbora composition root."""
    gateway.catalog_reader.set(authority.read)


async def _read_catalog(
    request: Request,
) -> tuple[EnhancedCatalog, WorkflowCapabilities]:
    reader = gateway_of(request).catalog_reader.get()
    if reader is None:
        raise HTTPException(
            status_code=503, detail="catalog authority is not configured"
        )
    try:
        return await reader()
    except HTTPException:
        raise
    except Exception as exc:
        logger.warning(
            "catalog authority read failed: error_type=%s error=%s",
            type(exc).__name__,
            str(exc)[:500],
        )
        raise HTTPException(
            status_code=503, detail="catalog authority unavailable"
        ) from exc


def register_enhanced_catalog_routes(app, *, prefix: str = "/api") -> None:
    """Mount the W6 browser contract with no WebUI or AU gateway dependency."""

    router = APIRouter(prefix=f"{prefix}/enhanced", tags=["catalog"])

    @router.get("/tools", response_model=EnhancedCatalog)
    async def tools(request: Request) -> EnhancedCatalog:
        catalog, _ = await _read_catalog(request)
        return catalog

    @router.get("/skills", response_model=list[CatalogEntry])
    async def skills(request: Request) -> list[CatalogEntry]:
        catalog, _ = await _read_catalog(request)
        return [item for item in catalog.components if item.kind == "skill"]

    @router.get("/workflows/capabilities", response_model=WorkflowCapabilities)
    async def workflow_capabilities(request: Request) -> WorkflowCapabilities:
        _, capabilities = await _read_catalog(request)
        return capabilities

    app.include_router(router)


__all__ = [
    "AgentCatalogReadPort",
    "AgentCatalogRecord",
    "CatalogEntry",
    "CatalogServer",
    "EnhancedCatalog",
    "EnhancedCatalogAuthority",
    "WorkflowCatalogReadPort",
    "WorkflowCatalogRecord",
    "configure_enhanced_catalog",
    "register_enhanced_catalog_routes",
]
