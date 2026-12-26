"""A use case is started by its name as a graph of its agents (ARBORA-FLEET-R100.4)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.run_graph import RunGraph, StepAgent
from arbora.fleet import server_registry
from arbora.usecase.run_graphs import UsecaseGraphs
from tests.test_usecase_prompts import _catalogue

pytestmark = pytest.mark.spec("ARBORA-FLEET-R100.4")

#: The server of each package; one of them has another name.
SERVERS = {"ticket-mcp": "tickets", "code-mcp": "code-mcp"}


@pytest.fixture
def graphs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> UsecaseGraphs:
    return UsecaseGraphs(
        _catalogue(tmp_path, monkeypatch), lambda name: SERVERS.get(name)
    )


def _ticket(graphs: UsecaseGraphs) -> RunGraph:
    return graphs.graph("usecase/ticket-to-code", {"which": "T-7"})


def test_each_step_has_the_agent_that_the_case_names(graphs: UsecaseGraphs) -> None:
    graph = _ticket(graphs)
    assistant = StepAgent("arbora", "default-agent")
    assert {step.step_id: step.agent for step in graph.steps} == {
        "ticket": StepAgent("tickets/responder", "template"),
        # The case names no agent for these two tools, so the person's assistant does it.
        "projects": assistant,
        "match": None,
        "link": assistant,
        "report": None,
        "answer": None,
    }
    assert [step.step_id for step in graph.steps if step.changes] == ["link"]


def test_the_steps_wait_as_the_case_says_and_the_answer_waits_for_all(
    graphs: UsecaseGraphs,
) -> None:
    after = {step.step_id: set(step.after) for step in _ticket(graphs).steps}
    assert after == {
        "ticket": set(),
        "projects": set(),
        "match": {"ticket", "projects"},
        "link": {"match"},
        "report": {"link"},
        "answer": {"ticket", "projects", "match", "link", "report"},
    }


def test_a_step_is_told_its_own_task_and_what_the_person_said(
    graphs: UsecaseGraphs,
) -> None:
    step = _ticket(graphs).step("ticket")
    assert step is not None
    assert "one step of a larger question: ticket." in step.prompt
    assert "Use the tool get_ticket of tickets." in step.prompt
    assert "which: T-7" in step.prompt
    assert "link_project" not in step.prompt


@pytest.mark.parametrize(
    ("inputs", "why"),
    [
        ({}, {"missing": ["which"]}),
        ({"which": "  "}, {"missing": ["which"]}),
        ({"which": "T-7", "who": "me"}, {"unexpected": ["who"]}),
    ],
)
def test_what_the_person_has_to_say_is_asked_for_by_name(
    graphs: UsecaseGraphs, inputs: dict[str, str], why: dict[str, list[str]]
) -> None:
    with pytest.raises(OperationRefused) as refused:
        graphs.graph("usecase/ticket-to-code", inputs)
    assert refused.value.code == "INVALID_ARGUMENT"
    assert refused.value.details == {"field": "workflow.inputs", **why}


@pytest.mark.parametrize("name", ["usecase/nothing", "usecase/not-built"])
def test_an_unknown_or_an_unbuilt_case_starts_nothing(
    graphs: UsecaseGraphs, name: str
) -> None:
    with pytest.raises(OperationRefused) as refused:
        graphs.graph(name, {})
    assert refused.value.code == "USECASE_UNKNOWN"


def test_a_missing_connector_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    graphs = UsecaseGraphs(_catalogue(tmp_path, monkeypatch), lambda _name: None)
    with pytest.raises(OperationRefused) as refused:
        _ticket(graphs)
    assert refused.value.code == "POLICY_DENIED"
    assert refused.value.details == {
        "reason": "connector_not_connected",
        "connector": "ticket-mcp",
    }


def test_a_package_is_known_by_its_verified_release_and_never_by_a_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    served = [SimpleNamespace(name=name) for name in ("tickets", "ticket-mcp")]
    view = SimpleNamespace(proven_packages={}, snapshot=lambda: served)
    monkeypatch.setattr(server_registry, "registry_view", lambda: view)
    assert server_registry.server_of_package("ticket-mcp") is None
    server_registry.note_proven_package("tickets", "Ticket_MCP")
    assert server_registry.server_of_package("ticket-mcp") == "tickets"
    server_registry.note_proven_package("gone", "code-mcp")
    assert server_registry.server_of_package("code-mcp") is None
