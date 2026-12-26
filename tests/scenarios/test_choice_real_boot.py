"""A plain question finds its agents on the real engine (ARBORA-A2A-R045, ARBORA-FLEET-R099.6).

arbora stores the case as a workflow while it loads the connectors. A signed-in person then
asks in their own words, sees the plan, and starts exactly it.
"""

from __future__ import annotations

import collections
import json
import threading
import uuid
from functools import partial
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
    return _ended(person, person.start(Part(cast(Any, None), "", ()), text, None))


def _over_a2a(person: Any, text: str, **named: Any) -> dict[str, Any]:
    """Start a run through the address of the protocol; ``named`` goes beside the words."""
    parts = [{"kind": "text", "text": text}]
    message = {"kind": "message", "role": "user", "parts": parts, "metadata": {}}
    sent = {**message, "messageId": uuid.uuid4().hex}
    params = {"message": sent, "blocking": False, **named}
    asked = {"op": "agents.run", "params": params, "idempotencyKey": uuid.uuid4().hex}
    body = {"jsonrpc": "2.0", "id": "1", "method": "arbora.op/invoke", "params": asked}
    return dict(person.asks.rpc(body))


def _begun_over_a2a(person: Any, text: str, **named: Any) -> dict[str, Any]:
    answer = _over_a2a(person, text, **named)
    assert "result" in answer, answer
    return dict(answer["result"]["result"]["value"])


def _ended(person: Any, task: dict[str, Any]) -> dict[str, Any]:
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


def _did(run: dict[str, Any]) -> dict[str, Any]:
    return {step["step_id"]: step["agent_id"] for step in run["graph"]["steps"]}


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
    agents = _did(plan)
    assert expected_agents(case).items() <= agents.items()
    # Looking at a plan starts nothing.
    assert tree._running(person) == {} and len(fleet.calls()) == before

    ended = _asked(person, case.question)
    assert (ended["state"], ended["choice"]) == ("done", plan["choice"])
    assert _did(ended) == agents
    called = sorted(call["tool"] for call in fleet.calls()[before:])
    assert called == sorted(step.tool for step in case.steps)


def _starts_by_its_name_over_a2a(person: Any, case: UsecaseCase) -> None:
    """The run has the graph of the case, as it has over HTTP and MCP."""
    agents = _did(_plan(person, case.question))
    named = {"id": f"usecase/{case.id}"}
    ended = _ended(person, _begun_over_a2a(person, "Please look.", workflow=named))
    assert (ended["state"], _did(ended)) == ("done", agents)
    assert (ended["choice"]["way"], ended["choice"]["id"]) == ("name", named["id"])
    unknown = _over_a2a(person, "Please look.", workflow={"id": "usecase/none"})
    assert unknown["error"]["data"]["error"]["code"] == "USECASE_UNKNOWN", unknown


@pytest.mark.spec("ARBORA-A2A-R042.3")
@pytest.mark.spec("ARBORA-A2A-R045")
@pytest.mark.spec("ARBORA-FLEET-R099.6")
def test_a_plain_question_runs_the_graph_that_was_shown(tmp_path: Path) -> None:
    tree._Model.may_go_on.set()
    stack = template._served(tmp_path, tree._gated)
    with bundled([_BY_ASSISTANT]), stack as (person, fleet, _stack):
        _runs_as_shown(person, fleet, _BY_ASSISTANT)
        _starts_by_its_name_over_a2a(person, _BY_ASSISTANT)
        # No workflow speaks of this, and one agent of arbora's own library does.
        code = _asked(person, "Review the change set and report code quality")
        assert (code["choice"]["way"], code["agent_id"]) == (
            "agent",
            "code-cartographer",
        )
        hello = _asked(person, "Hello there!")
        assert (hello["choice"]["way"], hello["agent_id"]) == ("assistant", "arbora")


_REVIEW = "Review the change set and report code quality"
_JOBS = "Scout open job postings that fit my resume"
_NOBODY = "Qwertz zyxwvu"


class _Splits(tree._Model):
    """Proposes three parts at first and two later.

    The two that wait for nobody go on only together.
    """

    asked: collections.Counter[str] = collections.Counter()
    may_go_on = threading.Event()
    together = threading.Barrier(2)

    def said(self, request: dict[str, Any]) -> dict[str, Any]:
        offered = [tool["function"]["name"] for tool in request.get("tools") or ()]
        if "final_result" in offered:
            self.asked["split"] += 1
            parts = [
                {"id": "code", "text": _REVIEW},
                {"id": "jobs", "text": _JOBS},
                {"id": "both", "text": _NOBODY, "needs": ["code", "jobs"]},
            ][: max(2, 4 - self.asked["split"])]
            function = {
                "name": "final_result",
                "arguments": json.dumps({"parts": parts}),
            }
            made = {"id": "call-split", "type": "function", "function": function}
            return {"role": "assistant", "content": None, "tool_calls": [made]}
        told = json.dumps(request["messages"])
        for text in (_REVIEW, _JOBS, _NOBODY):
            if f"part of a larger request: {text}" in told:
                self.asked[text] += 1
                if text != _NOBODY:
                    self.together.wait(60)
        return {"role": "assistant", "content": "done"}


@pytest.mark.spec("ARBORA-A2A-R045.3")
@pytest.mark.spec("ARBORA-A2A-R045.5")
def test_a_question_without_a_workflow_is_done_by_the_agents_of_its_parts(
    tmp_path: Path,
) -> None:
    stack = template._served(tmp_path, partial(tree._gated, model=_Splits))
    with stack as (person, _fleet, _stack):
        question = f"{_REVIEW}. {_JOBS}. {_NOBODY}."
        plan = _plan(person, question)
        assert plan["choice"]["way"] == "parts" and plan["missing"] == []
        steps = {step["step_id"]: step for step in plan["graph"]["steps"]}
        assert steps["part-1"]["agent_id"] == "code-cartographer"
        assert steps["part-2"]["agent_id"] == "job-scout"
        assert steps["part-3"]["agent_id"] == "arbora"
        assert "the assistant does part-3" in plan["choice"]["reason"]
        assert tree._running(person) == {} and _Splits.asked == {"split": 1}

        # The model would split it in another way now, and the plan that was shown runs.
        begun = _begun_over_a2a(person, question, plan=plan["plan"])
        ended = _ended(person, begun)
        chosen = {**plan["choice"], "plan": plan["plan"]}
        assert (ended["state"], ended["choice"]) == ("done", chosen)
        assert _did(ended) == _did(plan)
        assert _Splits.asked == {"split": 1, _REVIEW: 1, _JOBS: 1, _NOBODY: 1}
        refused = _over_a2a(person, question, plan=plan["plan"][:-1] + "x")
        told = refused["error"]["data"]["error"]["details"]
        assert told["reason"] == "plan_not_found" and "agents.plan" in told["next_step"]

        # Without its reference the question is planned once more, and the run says how.
        anew = _asked(person, question)
        assert (anew["state"], len(anew["graph"]["steps"])) == ("done", 3)
        assert _Splits.asked == {"split": 2, _REVIEW: 2, _JOBS: 2, _NOBODY: 1}

        # Nobody but the assistant speaks of a greeting, so no model is asked for parts.
        hello = _asked(person, "Hello there!")
        assert hello["choice"]["way"] == "assistant" and _Splits.asked["split"] == 2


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
