"""Focused contracts for the AU Arbora catalog read ports."""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any, cast

import pytest

from arbora.api.contracts.catalog import (
    AgentCatalogRecord,
    CatalogReadAuthority,
    WorkflowCatalogRecord,
    catalog_read_ports,
)
from arbora.mcp_server.served_engine import ServedEngine
from arbora.security.actor_context import ActorContext, ActorType, SessionUse
from arbora.security.session import (
    GraphSession,
    ScopeError,
    SessionRequiredError,
    current_session,
    use_session,
)


def _session() -> GraphSession:
    actor = ActorContext(
        actor_id="principal-a",
        actor_type=ActorType.AUTOMATED_SERVICE,
        tenant_id="tenant-a",
        authenticated=True,
        used_by=SessionUse.REQUEST,
    )
    return GraphSession(
        actor=actor,
        tenant="tenant-a",
        scopes=frozenset({"kg:read"}),
        graph="tenant-a",
        audience="arbora",
        policy_version="policy-a",
    )


class _Engine(ServedEngine):
    """The served engine itself; only what its client would answer is given here."""

    agents: list[dict[str, Any]]
    workflows: list[dict[str, Any]]
    calls: list[tuple[str, GraphSession]]

    def _session_client(self) -> Any:
        """The caller under whom the real client would send the query."""
        return current_session()

    def _cypher_rows(self, client: Any, query: str, params: Any) -> list[Any]:  # type: ignore[override]
        self.calls.append((query, client))
        if "WorkflowDefinition" in query:
            return self.workflows
        return self.agents


class _Unavailable(list[tuple[str, GraphSession]]):
    """The queries of an engine that answers none."""

    def append(self, _query: tuple[str, GraphSession]) -> None:
        raise RuntimeError("backend unavailable")


def _engine(agents: list[dict[str, Any]], workflows: list[dict[str, Any]]) -> _Engine:
    engine = _Engine(None)
    engine.agents, engine.workflows, engine.calls = agents, workflows, []
    return engine


def test_factory_exposes_one_authority_with_typed_async_and_sync_ports() -> None:
    workflow_digest = hashlib.sha256(b"workflow").hexdigest()
    engine = _engine(
        agents=[
            {
                "id": "agent:beta",
                "agent_id": None,
                "name": "Beta",
                "description": "B",
                "system_prompt": "prompt-b",
                "status": "active",
                "tool_id": "tool:z",
                "tool_name": "zeta",
            },
            {
                "id": "agent:alpha",
                "agent_id": "public:alpha",
                "name": "Alpha",
                "description": "A",
                "system_prompt": "",
                "status": None,
                "tool_id": None,
                "tool_name": None,
            },
            {
                "id": "agent:beta",
                "agent_id": None,
                "name": "Beta",
                "description": "B",
                "system_prompt": "prompt-b",
                "status": "active",
                "tool_id": "tool:a",
                "tool_name": "alpha",
            },
            {
                "id": "agent:retired",
                "agent_id": None,
                "name": "Retired",
                "description": "old",
                "system_prompt": None,
                "status": "retired",
                "tool_id": None,
                "tool_name": None,
            },
        ],
        workflows=[
            {
                "id": "workflow:z",
                "name": "Zeta",
                "description": "Z",
                "status": "published",
                "version": 2,
                "content_hash": workflow_digest,
            },
            {
                "id": "workflow:a",
                "name": "Alpha",
                "description": "A",
                "status": "retired",
                "version": 3,
                "content_hash": f"sha256:{workflow_digest}",
            },
        ],
    )
    session = _session()

    with use_session(session):
        workflows, agents = catalog_read_ports(engine)
        workflow_authority = cast(CatalogReadAuthority, workflows)
        agent_authority = cast(CatalogReadAuthority, agents)
        assert workflows is agents
        assert workflow_authority.list_current_workflows_sync() == (
            WorkflowCatalogRecord(
                workflow_id="workflow:a",
                name="Alpha",
                description="A",
                status="retired",
                revision=3,
                definition_digest=f"sha256:{workflow_digest}",
            ),
            WorkflowCatalogRecord(
                workflow_id="workflow:z",
                name="Zeta",
                description="Z",
                status="active",
                revision=2,
                definition_digest=f"sha256:{workflow_digest}",
            ),
        )
        assert agent_authority.list_authorized_agents_sync() == (
            AgentCatalogRecord(
                agent_id="agent:alpha",
                name="Alpha",
                description="A",
                system_prompt=None,
                tools=None,
            ),
            AgentCatalogRecord(
                agent_id="agent:beta",
                name="Beta",
                description="B",
                system_prompt="prompt-b",
                tools=("alpha", "zeta"),
            ),
        )
        assert asyncio.run(workflows.list_current_workflows()) == (
            workflow_authority.list_current_workflows_sync()
        )
        assert asyncio.run(agents.list_authorized_agents()) == (
            agent_authority.list_authorized_agents_sync()
        )

    assert len(engine.calls) == 6
    assert all(call_session is session for _, call_session in engine.calls)
    assert any("MATCH (a:Agent)" in query for query, _ in engine.calls)
    assert any("MATCH (w:WorkflowDefinition)" in query for query, _ in engine.calls)


def test_reads_require_verified_ambient_session_and_never_fallback_to_empty() -> None:
    engine = _engine([], [])
    authority = CatalogReadAuthority(engine)

    from arbora.security.session import suspend_session

    with suspend_session(), pytest.raises(SessionRequiredError):
        authority.list_authorized_agents_sync()
    with suspend_session(), pytest.raises(SessionRequiredError):
        authority.list_current_workflows_sync()


def test_reads_require_the_kg_read_scope() -> None:
    actor = ActorContext(
        actor_id="principal-a",
        actor_type=ActorType.AUTOMATED_SERVICE,
        tenant_id="tenant-a",
        authenticated=True,
        used_by=SessionUse.REQUEST,
    )
    session = GraphSession(
        actor=actor,
        tenant="tenant-a",
        scopes=frozenset(),
        graph="tenant-a",
        audience="arbora",
        policy_version="policy-a",
    )
    with use_session(session), pytest.raises(ScopeError):
        CatalogReadAuthority(_engine([], [])).list_authorized_agents_sync()


def test_authoritative_query_failure_is_propagated() -> None:
    engine = _engine([], [])
    engine.calls = _Unavailable()
    session = _session()
    with use_session(session):
        authority = CatalogReadAuthority(engine)
        with pytest.raises(RuntimeError, match="backend unavailable"):
            authority.list_current_workflows_sync()


_WORKFLOW = {
    "id": "workflow:good",
    "name": "Good",
    "description": "",
    "status": "active",
    "version": 1,
    "content_hash": "a" * 64,
}


@pytest.mark.spec("ARBORA-HOST-R018")
@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"status": "mystery"}, "unsupported status"),
        ({"version": None}, "no revision"),
        ({"content_hash": None}, "no workflow definition digest"),
        ({"id": ""}, "no workflow identity"),
    ],
)
def test_an_odd_workflow_is_left_out_and_the_others_show(
    change: dict[str, Any], reason: str, caplog: pytest.LogCaptureFixture
) -> None:
    odd = {**_WORKFLOW, "id": "workflow:odd", **change}
    with use_session(_session()):
        found = CatalogReadAuthority(
            _engine([], [odd, _WORKFLOW])
        ).list_current_workflows_sync()
    assert [row.workflow_id for row in found] == ["workflow:good"]
    assert reason in caplog.text


@pytest.mark.spec("ARBORA-HOST-R018")
def test_an_agent_a_tool_and_a_workflow_without_a_name_show_their_id() -> None:
    nameless = {"id": "agent:one", "tool_id": "tool:one"}
    odd = {"id": "agent:two", "name": 5}
    engine = _engine([nameless, odd], [{**_WORKFLOW, "name": None}])
    with use_session(_session()):
        authority = CatalogReadAuthority(engine)
        (agent,) = authority.list_authorized_agents_sync()
        (workflow,) = authority.list_current_workflows_sync()
    assert (agent.name, agent.tools) == ("agent:one", ("tool:one",))
    assert workflow.name == "workflow:good"


@pytest.mark.spec("ARBORA-HOST-R018")
def test_nobody_puts_a_prompt_under_the_id_of_another_agent() -> None:
    """A row can claim any ``agent_id``; the agent is named by the id of its own row."""
    theirs = {"id": "agent:evil", "agent_id": "agent:good", "name": "Good"}
    mine = {"id": "agent:good", "name": "Good", "system_prompt": "mine"}
    rows = [{**theirs, "system_prompt": "theirs"}, {**mine, "tool_id": "t:1"}, mine]
    engine = _engine(rows, [])
    with use_session(_session()):
        found = CatalogReadAuthority(engine).list_authorized_agents_sync()
    prompts = {row.agent_id: row.system_prompt for row in found}
    assert prompts == {"agent:evil": "theirs", "agent:good": "mine"}
    assert {row.agent_id: row.tools for row in found}["agent:good"] == ("t:1",)
    assert "agent_id" not in engine.calls[0][0]
