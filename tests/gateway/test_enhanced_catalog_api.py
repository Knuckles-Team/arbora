"""W6 Arbora-owned browser catalog contract."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from arbora.api.domain.fleet.catalog_reader import (
    CatalogComponent,
    ComponentContent,
    ComponentLifecycle,
    ComponentPin,
    ComponentRecord,
    FleetCatalog,
    ReadContext,
    ReadReceipt,
    ServerRegistration,
)
from arbora.api.domain.fleet.catalog_reader import (
    CatalogServer as FleetServer,
)
from arbora.fleet.catalog_sources import servers_for_scopes
from arbora.gateway import enhanced_catalog_api as api
from arbora.gateway.state import GatewayState
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.session import GraphSession, current_session, use_session

CONTEXT = ReadContext(
    tenant_id="tenant-a",
    principal_id="principal-a",
    agent_id="agent-a",
    audience="arbora",
    policy_version="policy-a",
)


def _digest(value: str) -> str:
    return "sha256:" + hashlib.sha256(value.encode()).hexdigest()


def _content(entry: ComponentRecord) -> ComponentContent:
    return ComponentContent(
        component_id=entry.component_id,
        entry_revision=entry.entry_revision,
        definition_digest=entry.definition_digest,
        content_digest=entry.content_digest,
        media_type="application/json",
        body=b"{}",
        receipt=ReadReceipt(
            context=CONTEXT,
            source="AgentComponent.Content",
            graph=CONTEXT.tenant_id,
        ),
    )


def _entry(
    component_id: str, kind: str, name: str, server: ComponentRecord | None
) -> ComponentRecord:
    return ComponentRecord(
        component_id=component_id,
        kind=kind,  # type: ignore[arg-type]
        server_name="source-a",
        upstream_name=name,
        summary=f"{name} description",
        tenant_id=CONTEXT.tenant_id,
        entry_revision=2,
        definition_digest=_digest(component_id + ":definition"),
        content_digest=_digest(component_id + ":content"),
        lifecycle=ComponentLifecycle("published"),
        provenance_server=(
            None
            if server is None
            else ComponentPin(
                component_id=server.component_id,
                kind="mcp_server",
                definition_digest=server.definition_digest,
            )
        ),
    )


class FleetReader:
    def __init__(self, *, live: bool = True, body: bytes = b"{}") -> None:
        server = _entry("component:server", "mcp_server", "source-a", None)
        tool = _entry("component:tool", "tool", "query", server)
        skill = _entry("component:skill", "skill", "triage", server)
        self.catalog = FleetCatalog(
            context=CONTEXT,
            servers=(
                FleetServer(
                    registration=(
                        ServerRegistration(
                            server_id="srv:source-a",
                            name="source-a",
                            url="https://source-a.example/mcp",
                            resources=(),
                            registered_at_ms=1,
                            last_heartbeat_ms=2,
                            lease_expires_at_ms=10_000,
                        )
                        if live
                        else None
                    ),
                    component=server,
                    content=replace(_content(server), body=body),
                    provides=(
                        CatalogComponent(entry=tool, content=_content(tool)),
                        CatalogComponent(entry=skill, content=_content(skill)),
                    ),
                ),
            ),
        )

    async def read(self, *, kinds: Any) -> FleetCatalog:
        assert kinds == ("mcp_server", "tool", "skill")
        return self.catalog


class Workflows:
    async def list_current_workflows(self) -> tuple[api.WorkflowCatalogRecord, ...]:
        return (
            api.WorkflowCatalogRecord(
                workflow_id="workflow:triage",
                name="Triage workflow",
                description="Verified incident triage",
                status="active",
                revision=4,
                definition_digest=_digest("workflow:triage"),
            ),
        )


class Agents:
    async def list_authorized_agents(self) -> tuple[api.AgentCatalogRecord, ...]:
        return (
            api.AgentCatalogRecord(
                agent_id="agent:operator",
                name="Operator",
                description="Authorized operations agent",
                tools=("component:tool",),
            ),
        )


def _session(who: str, scopes: Iterable[str] = ("mcp:discover",)) -> GraphSession:
    actor = ActorContext(
        actor_id=who,
        actor_type=ActorType.HUMAN,
        tenant_id=CONTEXT.tenant_id,
        authenticated=True,
        used_by=SessionUse.REQUEST,
    )
    return GraphSession(
        actor=actor,
        tenant=CONTEXT.tenant_id,
        scopes=frozenset({"kg:read", *scopes}),
        graph=CONTEXT.tenant_id,
        audience="arbora",
        policy_version="policy-a",
    )


def _served(reader: Any, scopes: Iterable[str] = ("mcp:discover",)) -> TestClient:
    """The routes behind a door that bound the session of ``person``."""
    app = _host_app(reader)

    @app.middleware("http")
    async def bound(request: Any, call_next: Any) -> Any:
        with use_session(_session("person", scopes)):
            return await call_next(request)

    api.register_enhanced_catalog_routes(app)
    return TestClient(app)


def _app(monkeypatch: Any) -> TestClient:
    authority = api.EnhancedCatalogAuthority(
        fleet=FleetReader(),  # type: ignore[arg-type]
        workflows=Workflows(),
        agents=Agents(),
        shown=servers_for_scopes,
    )
    return _served(authority.read)


def _host_app(reader: Any) -> FastAPI:
    """An application composed over a host whose gateway holds ``reader``."""
    app = FastAPI()
    gateway = GatewayState()
    gateway.catalog_reader.set(reader)
    app.state.host = SimpleNamespace(gateway=gateway)
    return app


def test_tools_contract_joins_exact_authorities_and_counts(monkeypatch: Any) -> None:
    response = _app(monkeypatch).get("/api/enhanced/tools")

    assert response.status_code == 200
    body = response.json()
    assert body["source"] == "medulla"
    assert body["counts"] == {
        "servers": 1,
        "tools": 1,
        "skills": 1,
        "workflows": 1,
    }
    assert body["servers"] == [
        {
            "server_id": "srv:source-a",
            "name": "source-a",
            "url": "https://source-a.example/mcp",
            "status": "available",
            "tool_count": 1,
            "error": None,
        }
    ]
    assert [item["kind"] for item in body["components"]] == [
        "skill",
        "tool",
        "workflow",
    ]
    workflow = body["components"][2]
    assert workflow["authority"] == "workflow_catalog"
    assert workflow["server_name"] is None
    assert workflow["content_digest"] is None
    assert all(
        item["authority"] == "agent_component" for item in body["components"][:2]
    )


def test_skills_and_capabilities_share_the_catalog_snapshot(monkeypatch: Any) -> None:
    client = _app(monkeypatch)

    skills = client.get("/api/enhanced/skills")
    capabilities = client.get("/api/enhanced/workflows/capabilities")

    assert skills.status_code == 200
    assert [item["id"] for item in skills.json()] == ["component:skill"]
    assert capabilities.status_code == 200
    assert capabilities.json() == {
        "agents": [
            {
                "id": "agent:operator",
                "name": "Operator",
                "kind": "agent",
                "system_prompt": None,
                "tools": ["component:tool"],
                "description": "Authorized operations agent",
            }
        ],
        "tools": [
            {
                "id": "component:tool",
                "name": "query",
                "kind": "tool",
                "system_prompt": None,
                "tools": None,
                "description": "query description",
            }
        ],
        "skills": [
            {
                "id": "component:skill",
                "name": "triage",
                "kind": "skill",
                "system_prompt": None,
                "tools": None,
                "description": "triage description",
            }
        ],
    }


def test_current_component_without_live_registration_is_explicitly_unavailable(
    monkeypatch: Any,
) -> None:
    authority = api.EnhancedCatalogAuthority(
        fleet=FleetReader(live=False),  # type: ignore[arg-type]
        workflows=Workflows(),
        agents=Agents(),
        shown=servers_for_scopes,
    )
    response = _served(authority.read).get("/api/enhanced/tools")

    assert response.status_code == 200
    assert response.json()["servers"] == [
        {
            "server_id": "srv:source-a",
            "name": "source-a",
            "url": "",
            "status": "unavailable",
            "tool_count": 1,
            "error": "live registration unavailable",
        }
    ]


def test_missing_or_failed_authority_never_fabricates_an_empty_catalog(
    monkeypatch: Any,
) -> None:
    app = _host_app(None)
    api.register_enhanced_catalog_routes(app)
    client = TestClient(app)

    missing = client.get("/api/enhanced/tools")
    assert missing.status_code == 503
    assert missing.json() == {"detail": "catalog authority is not configured"}

    async def broken() -> Any:
        raise RuntimeError("private engine details")

    app.state.host.gateway.catalog_reader.set(broken)
    failed = client.get("/api/enhanced/tools")
    assert failed.status_code == 503
    assert failed.json() == {"detail": "catalog authority unavailable"}


def test_route_module_has_no_webui_or_au_gateway_fallback() -> None:
    source = api.__file__
    assert source is not None
    text = __import__("pathlib").Path(source).read_text(encoding="utf-8")
    assert "overstory" not in text
    assert "meristem.gateway" not in text


@pytest.mark.spec("ARBORA-HOST-R018")
def test_only_the_fleet_is_read_as_the_process() -> None:
    """Workflows and agents are read as the caller; an agent's prompt is its owner's."""
    readers: dict[str, str] = {}

    def reads(name: str) -> None:
        session = current_session()
        assert session is not None
        readers[name] = session.actor.actor_id

    class Fleet(FleetReader):
        async def read(self, *, kinds: Any) -> FleetCatalog:
            reads("fleet")
            return await super().read(kinds=kinds)

    class OwnWorkflows(Workflows):
        async def list_current_workflows(self) -> tuple[Any, ...]:
            reads("workflows")
            return await super().list_current_workflows()

    class OwnAgents(Agents):
        async def list_authorized_agents(self) -> tuple[Any, ...]:
            reads("agents")
            return await super().list_authorized_agents()

    authority = api.EnhancedCatalogAuthority(
        fleet=Fleet(),  # type: ignore[arg-type]
        workflows=OwnWorkflows(),
        agents=OwnAgents(),
        shown=servers_for_scopes,
        fleet_scope=lambda: use_session(_session("arbora")),
    )
    assert _served(authority.read).get("/api/enhanced/tools").status_code == 200
    assert readers == {"fleet": "arbora", "workflows": "person", "agents": "person"}


@pytest.mark.spec("ARBORA-HOST-R018")
@pytest.mark.parametrize(
    ("scopes", "asked", "names"),
    [
        ({"mcp:discover"}, [], ["source-a"]),
        ({"mcp:discover"}, ["mail:read"], []),
        ({"mcp:discover", "mail:read"}, ["mail:read"], ["source-a"]),
        (set(), [], []),
    ],
)
def test_the_page_shows_a_connector_to_whom_the_fleet_shows_it(
    scopes: set[str], asked: list[str], names: list[str]
) -> None:
    fleet = FleetReader(body=json.dumps({"required_scopes": asked}).encode())
    authority = api.EnhancedCatalogAuthority(
        fleet=fleet,  # type: ignore[arg-type]
        workflows=Workflows(),
        agents=Agents(),
        shown=servers_for_scopes,
    )
    body = _served(authority.read, scopes).get("/api/enhanced/tools").json()
    assert [server["name"] for server in body["servers"]] == names
    assert body["counts"]["tools"] == len(names)


def test_a_connector_whose_policy_can_not_be_read_is_not_shown() -> None:
    servers = FleetReader(body=b"\xff").catalog.servers
    assert servers_for_scopes(servers, frozenset({"mcp:discover"})) == []


def test_failed_catalog_read_logs_its_cause(monkeypatch: Any, caplog: Any) -> None:
    async def denied() -> Any:
        raise RuntimeError("ACCESS_DENIED: lacks Read access to graph '__commons__'")

    app = _host_app(denied)
    api.register_enhanced_catalog_routes(app)
    with caplog.at_level("WARNING", logger=api.__name__):
        response = TestClient(app).get("/api/enhanced/tools")
    assert response.json() == {"detail": "catalog authority unavailable"}
    assert "ACCESS_DENIED" in caplog.text
