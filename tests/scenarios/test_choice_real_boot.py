"""A plain question finds its agents on the real engine (ARBORA-A2A-R045, ARBORA-FLEET-R099.6).

arbora stores the case as a workflow while it loads the connectors. A signed-in person then
asks in their own words, sees the plan, and starts exactly it.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import pytest

from arbora.usecase.catalogue import UsecaseCase
from tests import test_real_boot as real_boot
from tests.scenarios import test_agent_graph_real_boot as tree
from tests.scenarios import test_template_start_real_boot as template
from tests.scenarios import test_use_cases as cases
from tests.scenarios._use_case_named import bundled, expected_agents
from tests.scenarios._use_case_parts import Part

pytestmark = tree.pytestmark

#: The same shape without an agent of a connector: the person's assistant does each step.
_BY_ASSISTANT = UsecaseCase.model_validate(
    {
        **tree._CASE.model_dump(mode="json"),
        "id": "by-the-assistant",
        "question": "What do my watched machines and my newsletters look like?",
        "agents": [],
        "steps": [
            {**step.model_dump(mode="json"), "agent": ""} for step in tree._CASE.steps
        ],
    }
)


def _asked(person: Any, text: str) -> dict[str, Any]:
    task = person.start(Part(cast(Any, None), "", ()), text, None)
    tree._until(
        person,
        lambda: tree._state(person, task) in cases._ENDED,
        "the end of the run",
        180,
    )
    return dict(person.state(task["id"], []))


def _plan(person: Any, question: str) -> dict[str, Any]:
    answer = person.asks.answer("agents.plan", {"question": question})
    return dict(answer["value"])


def _found(person: Any, case: UsecaseCase) -> None:
    """The workflow is stored after the loading of the connectors."""
    name = f"usecase/{case.id}"
    real_boot._wait(
        lambda: _plan(person, case.question)["choice"]["id"] == name,
        timeout=120,
        what=f"the workflow {name}: {_plan(person, case.question)['choice']}",
        logs=None,
    )


def _runs_as_shown(person: Any, fleet: Any, case: UsecaseCase) -> None:
    _found(person, case)
    plan, before = _plan(person, case.question), len(fleet.calls())
    assert plan["missing"] == [] and plan["choice"]["way"] == "workflow"
    agents = {step["step_id"]: step["agent_id"] for step in plan["graph"]["steps"]}
    assert expected_agents(case).items() <= agents.items()
    # Looking at a plan starts nothing.
    assert tree._running(person) == {} and len(fleet.calls()) == before

    ended = _asked(person, case.question)
    assert (ended["state"], ended["choice"]) == ("done", plan["choice"])
    did = {step["step_id"]: step["agent_id"] for step in ended["graph"]["steps"]}
    assert did == agents
    called = sorted(call["tool"] for call in fleet.calls()[before:])
    assert called == sorted(step.tool for step in case.steps)


@pytest.mark.spec("ARBORA-A2A-R045")
@pytest.mark.spec("ARBORA-FLEET-R099.6")
def test_a_plain_question_runs_the_graph_that_was_shown(tmp_path: Path) -> None:
    tree._Model.may_go_on.set()
    stack = template._served(tmp_path, tree._gated)
    with bundled([_BY_ASSISTANT]), stack as (person, fleet, _stack):
        _runs_as_shown(person, fleet, _BY_ASSISTANT)
        # No workflow speaks of this, and one agent of arbora's own library does.
        code = _asked(person, "Review the change set and report code quality")
        assert (code["choice"]["way"], code["agent_id"]) == (
            "agent",
            "code-cartographer",
        )
        hello = _asked(person, "Hello there!")
        assert (hello["choice"]["way"], hello["agent_id"]) == ("assistant", "arbora")


@pytest.mark.spec("ARBORA-A2A-R045")
@pytest.mark.spec("ARBORA-FLEET-R099.6")
def test_a_plain_question_finds_the_agents_of_connectors(tmp_path: Path) -> None:
    tree._Model.may_go_on.set()
    stack = template._served(tmp_path, tree._gated)
    with bundled([tree._CASE]), stack as (person, fleet, _stack):
        _runs_as_shown(person, fleet, tree._CASE)
        # Without a workflow, the one agent that speaks of it does the question.
        alone = _asked(person, "Service reliability: which monitors are down?")
        assert (alone["choice"]["way"], alone["agent_id"]) == (
            "agent",
            "uptime-kuma/uptime-kuma-agent-service-reliability-engineer",
        )
