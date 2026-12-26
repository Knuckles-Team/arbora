"""The use cases as stored workflows of the engine (ARBORA-FLEET-R099.6)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from medulla import EngineResponseError

from arbora.api.domain.agent_host.agent_refusal import AgentStartRefused
from arbora.core.run_graph import RunGraph
from arbora.mcp_server.process_send import require_own
from arbora.usecase.catalogue import catalogue_from_document
from arbora.usecase.run_graphs import UsecaseGraphs
from arbora.usecase.workflow_records import WORKFLOW_LABEL, WorkflowRecords
from tests.test_usecase_prompts import _catalogue, _document

pytestmark = pytest.mark.spec("ARBORA-FLEET-R099.6")

TICKET = "usecase/ticket-to-code"
SERVERS = {"ticket-mcp": "tickets", "code-mcp": "code-mcp"}


class Registry:
    """The engine's registry: one node for each identity, and no way back to active."""

    def __init__(self) -> None:
        self.nodes: dict[tuple[str, str, str], dict[str, Any]] = {}
        self.writes = 0
        self.digest = "sha256:" + "1" * 64
        self.missing: set[str] = set()
        self.refused: set[str] = set()

    async def send(self, method: str, params: dict[str, Any], _tenant: str) -> Any:
        require_own(method, params)
        if method == "GetNodesByLabel":
            assert params["label"] == WORKFLOW_LABEL
            return [[str(name), node] for name, node in self.nodes.items()]
        assert method == "WorkflowRegistry"
        new = params["op"]["registration"]
        identity = tuple(new["identity"].values())
        if identity[0] in self.refused:
            raise EngineResponseError("AGENT_UNKNOWN: no such agent is published")
        old = self.nodes.get(identity)
        assert new["lifecycle"] == "active" or old is not None
        assert old is None or (old["lifecycle"], new["lifecycle"]) != (
            "withdrawn",
            "active",
        )
        assert {step["agent"]["version"] for step in new["steps"]} == {"v"}
        self.nodes[identity] = {**new["identity"], **new}
        self.writes += 1
        return new

    async def pinned(self, graph: RunGraph) -> RunGraph:
        for agent in graph.agents:
            if agent.agent_id in self.missing:
                raise AgentStartRefused("agent_not_set_up", agent=agent.agent_id)
        return graph.with_agents(
            lambda agent: replace(agent, version="v", definition_digest=self.digest)
        )

    def state(self) -> list[tuple[str, str]]:
        return sorted(
            (node["version"], node["lifecycle"])
            for node in self.nodes.values()
            if node["workflow_id"] == TICKET
        )


@pytest.fixture
def graphs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> UsecaseGraphs:
    return UsecaseGraphs(_catalogue(tmp_path, monkeypatch), SERVERS.get)


async def test_each_case_is_registered_once_and_changes_with_its_catalogue(
    graphs: UsecaseGraphs,
) -> None:
    engine = Registry()
    records = WorkflowRecords(graphs, engine.send, "tenant:one", engine.pinned)
    await records.refresh()
    assert engine.state() == [("1", "active")]
    [node] = [n for n in engine.nodes.values() if n["workflow_id"] == TICKET]
    steps = {step["step_id"]: step for step in node["steps"]}
    assert steps["link"]["changes"] and not steps["ticket"]["changes"]
    assert steps["ticket"]["agent"]["agent_id"] == "tickets/responder"
    # A step without an agent is the assistant's, so the engine can start the whole.
    assert steps["answer"]["agent"]["agent_id"] == "arbora"

    before = engine.writes
    await records.refresh()
    assert engine.writes == before

    # A new definition of an agent gives a new version, and the old one takes no new work.
    engine.digest = "sha256:" + "2" * 64
    await records.refresh()
    assert engine.state() == [("1", "withdrawn"), ("2", "active")]


async def test_a_case_that_can_not_run_is_not_stored_until_it_can(
    graphs: UsecaseGraphs,
) -> None:
    engine = Registry()
    engine.missing = {"tickets/responder"}
    records = WorkflowRecords(graphs, engine.send, "tenant:one", engine.pinned)
    await records.refresh()
    assert engine.state() == []
    engine.missing = set()
    await records.refresh()
    assert engine.state() == [("1", "active")]


async def test_a_refused_case_holds_up_no_other(
    graphs: UsecaseGraphs, caplog: pytest.LogCaptureFixture
) -> None:
    engine = Registry()
    names = [f"usecase/{case.id}" for case in graphs.cases]
    assert len(names) > 1
    engine.refused = {names[0]}
    await WorkflowRecords(graphs, engine.send, "tenant:one", engine.pinned).refresh()
    assert {name for name, *_rest in engine.nodes} == set(names[1:])
    assert names[0].removeprefix("usecase/") in caplog.text


async def test_a_case_that_left_the_catalogue_takes_no_new_work(
    graphs: UsecaseGraphs,
) -> None:
    engine = Registry()
    await WorkflowRecords(graphs, engine.send, "tenant:one", engine.pinned).refresh()
    own = {**next(iter(engine.nodes.values())), "workflow_id": "mine"}
    engine.nodes["mine", "1", "x"] = own
    empty: Any = SimpleNamespace(cases=())
    await WorkflowRecords(empty, engine.send, "tenant:one", engine.pinned).refresh()
    assert engine.state() == [("1", "withdrawn")]
    # The workflow of a person is not arbora's to change.
    assert engine.nodes["mine", "1", "x"]["lifecycle"] == "active"


@pytest.mark.spec("ARBORA-FLEET-R099.9")
def test_a_case_with_many_tools_is_served() -> None:
    """Each agent brings its own tools, so a case has no limit of tools of its own."""
    document = _document()
    case = next(c for c in document["use_cases"] if c["id"] == "ticket-to-code")
    first = next(step for step in case["steps"] if step["id"] == "ticket")
    more = [f"look-{number}" for number in range(40)]
    case["steps"] += [{**first, "id": name, "tool": name} for name in more]
    catalogue = catalogue_from_document(document, upstream={})
    graph = UsecaseGraphs(catalogue, SERVERS.get).graph(TICKET, {"which": "T-1"})
    assert set(more) <= {step.step_id for step in graph.steps}
