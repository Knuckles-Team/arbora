"""Who does a request that names nobody (ARBORA-A2A-R045)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a.agent_start import AgentStartRefused
from arbora.a2a.choice import CHOICE_KEY, Start, plan_shown, start_of
from arbora.a2a.routing import A2ARouteDecision
from arbora.a2a.run_budget import BudgetLimits
from arbora.a2a.shown_plans import ShownPlans
from arbora.a2a.task_projection import _made_of
from arbora.api.domain.a2a.models import A2AMessage
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.agents import ChoiceMade, PlanShown
from arbora.core.run_graph import RunGraph, StepAgent
from arbora.core.tree_budget import TreeBudget
from arbora.security.session import use_session
from arbora.usecase.run_graphs import UsecaseGraphs
from tests.a2a._choosing_engine import ChoosingEngine
from tests.a2a._kept_records import KeptRecords
from tests.a2a.test_agent_steps import session
from tests.test_usecase_prompts import _catalogue

ASSISTANT = A2ARouteDecision(agent_name="arbora", selection_mode="default-agent")
TICKET = "usecase/ticket-to-code"
MAILER = "listmonk/operator"
SERVERS = {"ticket-mcp": "tickets", "code-mcp": "code-mcp"}


class Authority:
    """The run service: its choice, its pins and the runs it has started."""

    def __init__(self, choice: Any) -> None:
        self.choice = choice
        self.agents = self
        self.runs: dict[str, dict[str, Any]] = {}
        #: The present revision of an agent; ``1`` for one that is not named.
        self.revisions: dict[str, str] = {}
        #: Why an agent may not start.
        self.blocked: dict[str, str] = {}
        #: What the operator gives to each start that names no budget.
        self.limits = BudgetLimits()
        self.kept = KeptRecords()
        self.plans = ShownPlans(lambda: self.kept)

    async def run_of_key(self, key: str) -> dict[str, Any] | None:
        return self.runs.get(key)

    async def require_allowed(self, _session: Any) -> None:
        """Nobody has stopped all agents."""

    async def pinned(self, graph: RunGraph, _session: Any) -> RunGraph:
        return graph

    async def now(self, graph: RunGraph, _tenant: str) -> RunGraph:
        return graph.with_agents(self._revised)

    def _revised(self, agent: StepAgent) -> StepAgent:
        if reason := self.blocked.get(agent.agent_id):
            raise AgentStartRefused(reason, agent=agent.agent_id)
        version = self.revisions.get(agent.agent_id, "1")
        return replace(agent, version=version, definition_digest=f"sha256:{version}")


@pytest.fixture
def engine(monkeypatch: pytest.MonkeyPatch) -> ChoosingEngine:
    # The receipt of a recorded answer can not be made here; the real engine makes it.
    monkeypatch.setattr(
        "medulla.decision_client.verify_task_plan_receipt",
        lambda record, asked, expected_principal: record["answer"]["value"],
    )
    return ChoosingEngine()


@pytest.fixture
def authority(
    engine: ChoosingEngine, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Authority:
    catalogue = _catalogue(tmp_path, monkeypatch)
    return Authority(engine.choice(UsecaseGraphs(catalogue, SERVERS.get)))


def _message(text: str, **metadata: str) -> A2AMessage:
    return A2AMessage.model_validate(
        {
            "role": "user",
            "messageId": "m-1",
            "parts": [{"kind": "text", "text": text}],
            "metadata": metadata,
        }
    )


async def _start(authority: Authority, text: str, key: str = "k-1") -> Start:
    with use_session(session()):
        return await start_of(authority, _message(text), ASSISTANT, None, key)


@pytest.mark.spec("ARBORA-A2A-R045")
async def test_a_question_gets_its_workflow_or_one_agent_or_the_assistant(
    engine: ChoosingEngine, authority: Authority
) -> None:
    engine.workflows = {TICKET: 0.8, "usecase/other": 0.3}
    engine.agents = {MAILER: 0.7, "arbora": 0.2}
    words = "Which project does the ticket T-7 belong to?"
    start = await _start(authority, words)
    assert start.graph is not None and start.graph.workflow_id == TICKET
    # Every step reads the words of the person, and nobody asked for the inputs one by one.
    assert start.graph.said == words
    assert start.route == ASSISTANT and engine.asked == ["workflow_query"]

    engine.workflows = {TICKET: 0.4}
    start = await _start(authority, "Prepare the mailing list")
    assert start.graph is None
    assert (start.route.agent_name, start.route.selection_mode) == (MAILER, "template")

    # The assistant of the web page is the same assistant, with fewer tools.
    engine.agents = {"webui-assistant": 0.7}
    start = await _start(authority, "What is my default page?")
    assert (start.route, start.choice["id"]) == (ASSISTANT, "arbora")

    engine.agents = {}
    start = await _start(authority, "Hello, how are you?")
    assert (start.route, start.graph) == (ASSISTANT, None)


@pytest.mark.spec("ARBORA-A2A-R045")
async def test_a_name_is_never_chosen_for(
    engine: ChoosingEngine, authority: Authority
) -> None:
    named = A2ARouteDecision(agent_name="forge", selection_mode="named-agent")
    start = await start_of(authority, _message("x"), named, None, "k")
    assert start.route == named and engine.asked == []
    assert start.choice["way"] == "name"
    # A profile of the assistant is a choice of the assistant.
    profile = _message("x", assistant_profile_ref="mine")
    assert await start_of(authority, profile, ASSISTANT, None, "k") == Start(ASSISTANT)
    assert engine.asked == []


@pytest.mark.spec("ARBORA-A2A-R045")
async def test_the_same_key_keeps_its_choice(
    engine: ChoosingEngine, authority: Authority
) -> None:
    engine.workflows = {TICKET: 0.8}
    first = await _start(authority, "Which project?")
    assert first.graph is not None
    authority.runs["k-1"] = {
        "metadata": {
            CHOICE_KEY: first.choice,
            "a2a_route": first.route.model_dump(mode="json", by_alias=True),
            "a2a_graph": first.graph.record(),
        }
    }
    engine.workflows, engine.asked = {}, []
    assert await _start(authority, "Which project?") == first
    assert engine.asked == []


@pytest.mark.spec("ARBORA-A2A-R045")
async def test_an_engine_that_does_not_answer_starts_nothing(
    engine: ChoosingEngine, authority: Authority
) -> None:
    engine.fault = ConnectionError("the engine is away")
    with pytest.raises(ConnectionError):
        await _start(authority, "Which project?")
    # An unknown reason is a fault as well, and never the assistant.
    engine.fault = RuntimeError("PLAN_BOUNDS: too many")
    with pytest.raises(RuntimeError, match="PLAN_BOUNDS"):
        await _start(authority, "Which project?")


@pytest.mark.spec("ARBORA-A2A-R045")
@pytest.mark.parametrize(
    ("code", "said"),
    [
        ("AGENT_UNKNOWN", "is gone"),
        ("AGENT_DIGEST_CHANGED", "has changed"),
        ("AGENT_TAKES_NO_NEW_WORK", "takes no new work"),
        ("AGENT_AMBIGUOUS", "shares its name with another one"),
    ],
)
async def test_an_agent_that_can_not_do_its_step_is_said_in_words(
    engine: ChoosingEngine, authority: Authority, code: str, said: str
) -> None:
    engine.fault = RuntimeError(f"{code}: writer")
    start = await _start(authority, "Which project?")
    assert (start.route, start.graph) == (ASSISTANT, None)
    assert said in start.choice["reason"] and code not in start.choice["reason"]


@pytest.mark.spec("ARBORA-A2A-R045.1")
async def test_the_record_holds_the_way_the_scores_and_the_reason(
    engine: ChoosingEngine, authority: Authority
) -> None:
    engine.workflows = {TICKET: 0.8} | {f"usecase/{n}": 0.1 for n in range(9)}
    start = await _start(authority, "Which project?")
    [ticket, *_others] = start.choice["candidates"]
    assert ticket == {"id": TICKET, "score": 0.8}
    assert (len(start.choice["candidates"]), start.choice["more"]) == (8, 2)

    engine.workflows, engine.agents = {}, {MAILER: 0.7, "forge": 0.4}
    start = await _start(authority, "Prepare the mailing list")
    assert start.choice == {
        "way": "agent",
        "id": MAILER,
        "reason": "no stored workflow answers it; it speaks of: mailing, list",
        "candidates": [{"id": MAILER, "score": 0.7}, {"id": "forge", "score": 0.4}],
    }
    shown = _made_of({CHOICE_KEY: start.choice})["choice"]
    assert ChoiceMade.model_validate(shown).way == "agent"


@pytest.mark.spec("ARBORA-A2A-R045.2")
async def test_a_tie_is_never_settled_by_chance(
    engine: ChoosingEngine, authority: Authority
) -> None:
    engine.workflows = {TICKET: 0.8, "usecase/other": 0.79}
    engine.agents = {MAILER: 0.7, "forge": 0.7}
    start = await _start(authority, "Prepare the mailing list")
    assert (start.route, start.graph) == (ASSISTANT, None)
    reason = start.choice["reason"]
    assert all(name in reason for name in (TICKET, "usecase/other", MAILER, "forge"))


@pytest.mark.spec("ARBORA-FLEET-R055.1")
async def test_the_plan_says_the_budget_of_a_start_that_names_none(
    engine: ChoosingEngine, authority: Authority
) -> None:
    engine.agents = {MAILER: 0.7}
    for budget, text in ((None, "no limit set"), (TreeBudget(tokens=9), None)):
        authority.limits = BudgetLimits(budget)
        with use_session(session()):
            told = await plan_shown(authority, f"Mail the list, {text}")
        shown = PlanShown.model_validate(told).budget
        assert (shown.limit, shown.text) == (budget, text)


@pytest.mark.spec("ARBORA-A2A-R043.4")
async def test_a_plan_that_a_cost_without_a_price_stops_says_so(
    engine: ChoosingEngine, authority: Authority
) -> None:
    engine.agents = {MAILER: 0.7}
    authority.limits = BudgetLimits(TreeBudget(cost=2.0), priced=False)
    with use_session(session()):
        told = PlanShown.model_validate(await plan_shown(authority, "Mail the list"))
    assert "the model has no price" in " ".join(told.missing) and told.plan is None


async def test_the_plan_is_shown_and_nothing_starts(
    engine: ChoosingEngine, authority: Authority
) -> None:
    engine.workflows = {TICKET: 0.8}
    with use_session(session()):
        shown = PlanShown.model_validate(await plan_shown(authority, "Which project?"))
    assert [step.step_id for step in shown.graph.steps if step.changes] == ["link"]
    assert all(step.run_id is None for step in shown.graph.steps)

    engine.workflows, engine.agents = {}, {MAILER: 0.7}
    with use_session(session()):
        shown = PlanShown.model_validate(await plan_shown(authority, "Mail the list"))
    assert [step.agent_id for step in shown.graph.steps] == [MAILER]
    with pytest.raises(OperationRefused, match="UNAVAILABLE"):
        await plan_shown(SimpleNamespace(choice=None), "x")


@pytest.mark.spec("ARBORA-A2A-R045")
async def test_an_agent_of_a_folder_is_never_chosen_without_one(
    engine: ChoosingEngine, authority: Authority
) -> None:
    engine.agents = {"folder-coder": 0.5, MAILER: 0.1}
    start = await _start(authority, "Find the tool that reads a note")
    assert (start.route, start.choice["id"]) == (ASSISTANT, "arbora")
    assert "works only in an opened folder" in start.choice["reason"]
