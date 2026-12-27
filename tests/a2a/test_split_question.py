"""A question for several agents becomes a graph of its parts (ARBORA-A2A-R045.3)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from arbora.a2a.agent_start import AgentStartRefused
from arbora.a2a.choice import plan_shown
from arbora.a2a.question_parts import PartsUnusable, ProposedParts
from arbora.api.ops.agents import ChoiceMade, PlanShown
from arbora.builtin_agents.catalog import FOLDER_AGENTS
from arbora.core.budget_scope import note_early_use
from arbora.core.run_graph import ANSWER_STEP, RunGraph
from arbora.core.tree_budget import Amount
from arbora.security.session import use_session
from arbora.usecase.run_graphs import UsecaseGraphs
from tests.a2a._choosing_engine import ChoosingEngine
from tests.a2a.test_agent_steps import session
from tests.a2a.test_choice_of_agents import (
    ASSISTANT,
    MAILER,
    SERVERS,
    TICKET,
    Authority,
    _start,
    engine,
)
from tests.test_usecase_prompts import _catalogue

__all__ = ["engine"]

ASKED = "Mail the list, read the logs and compare both"


class Model:
    """Proposes ``parts``, each ``(id, text, *needs)``, and counts how often it is asked."""

    def __init__(self) -> None:
        self.parts: list[tuple[str, ...]] = [
            ("mail", "mail the list"),
            ("logs", "read the logs"),
            ("both", "compare both", "mail", "logs"),
        ]
        self.fault: Exception | None = None
        self.asked = 0
        self.used = Amount()

    async def __call__(self, _text: str) -> ProposedParts:
        self.asked += 1
        note_early_use(self.used)
        if self.fault is not None:
            raise self.fault
        rows = [{"id": i, "text": t, "needs": needs} for i, t, *needs in self.parts]
        return ProposedParts.model_validate({"parts": rows})


@pytest.fixture
def model() -> Model:
    return Model()


@pytest.fixture
def authority(
    engine: ChoosingEngine,
    model: Model,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Authority:
    catalogue = _catalogue(tmp_path, monkeypatch)
    engine.agents = {MAILER: 0.7, "forge": 0.4}
    engine.takes = {
        "mail the list": MAILER,
        "read the logs": "fleet-ops",
        "compare both": "forge",
    }
    return Authority(engine.choice(UsecaseGraphs(catalogue, SERVERS.get), model))


def _agents(graph: RunGraph | None) -> dict[str, str]:
    """The agent of each step; the assistant words the answer and calls nothing."""
    assert graph is not None
    return {s.step_id: s.agent.agent_id if s.agent else "" for s in graph.steps}


@pytest.mark.spec("ARBORA-A2A-R045.3")
async def test_a_question_for_two_agents_gets_two_steps(
    model: Model, authority: Authority
) -> None:
    start = await _start(authority, ASKED)
    assert _agents(start.graph) == {
        "part-1": MAILER,
        "part-2": "fleet-ops",
        "part-3": "forge",
        ANSWER_STEP: "",
    }
    assert start.graph is not None
    after = {step.step_id: set(step.after) for step in start.graph.steps}
    # The first two start together, the third waits for both, the answer for all.
    assert (after["part-1"], after["part-2"]) == (set(), set())
    assert after["part-3"] == {"part-1", "part-2"}
    assert after[ANSWER_STEP] == {"part-1", "part-2", "part-3"}
    assert start.graph.said == ASKED and start.route == ASSISTANT
    assert model.asked == 1
    made = ChoiceMade.model_validate(start.choice)
    assert made.way == "parts" and "it has 3 parts" in made.reason
    # What is stored is what is led.
    assert RunGraph.of_record(start.graph.record()) == start.graph


@pytest.mark.spec("ARBORA-A2A-R045.3")
async def test_the_assistant_takes_a_part_without_an_agent_and_says_so(
    engine: ChoosingEngine, model: Model, authority: Authority
) -> None:
    engine.takes["read the logs"] = ""
    engine.takes["compare both"] = "forge, fleet-ops"
    start = await _start(authority, ASKED)
    agents = _agents(start.graph)
    assert (agents["part-1"], agents["part-2"]) == (MAILER, "arbora")
    assert agents["part-3"] == "arbora"
    reason = start.choice["reason"]
    assert "the assistant does part-2, because no agent speaks of it" in reason
    assert "part-3, because forge and fleet-ops fit equally well" in reason
    assert model.asked == 1


@pytest.mark.spec("ARBORA-A2A-R045.3")
async def test_every_part_has_a_doer_when_the_engine_names_only_the_first(
    engine: ChoosingEngine, model: Model, authority: Authority
) -> None:
    model.parts = [("mail", "mail the list")]
    model.parts += [(f"p{at}", f"task {at}") for at in range(40)]
    start = await _start(authority, ASKED)
    agents = _agents(start.graph)
    assert list(agents.values()) == [MAILER, *["arbora"] * 40, ""]
    assert "part-2, because no agent speaks of it" in start.choice["reason"]
    assert start.choice["reason"].endswith("and 36 more")
    ChoiceMade.model_validate(start.choice)
    assert model.asked == 1


@pytest.mark.spec("ARBORA-A2A-R045.3")
@pytest.mark.parametrize(
    ("parts", "why"),
    [
        ([], "there are none"),
        ([("a", "x", "b"), ("b", "y", "a")], "they wait for each other"),
        ([("a", "x"), ("b", "y", "c")], "one needs a part that is not there"),
        ([("a", "x"), ("a", "y")], "two of them have one name"),
        ([("a", "x" * 60_000), ("b", "y")], "they are too large for one run"),
        ([("a", "x")], "it is one task"),
    ],
)
async def test_unusable_parts_leave_the_one_agent_and_the_record_says_why(
    model: Model, authority: Authority, parts: list[tuple[str, ...]], why: str
) -> None:
    model.parts = parts
    start = await _start(authority, ASKED)
    assert (start.graph, start.route.agent_name) == (None, MAILER)
    assert why in start.choice["reason"] and model.asked == 1


@pytest.mark.spec("ARBORA-A2A-R045.3")
async def test_a_model_that_proposes_nothing_is_not_asked_again(
    model: Model, authority: Authority
) -> None:
    model.fault = PartsUnusable("the model proposed no parts")
    start = await _start(authority, ASKED)
    assert start.route.agent_name == MAILER and model.asked == 1
    assert "the model proposed no parts" in start.choice["reason"]


@pytest.mark.spec("ARBORA-A2A-R045.3")
async def test_a_greeting_or_a_stored_workflow_costs_no_model_request(
    engine: ChoosingEngine, model: Model, authority: Authority
) -> None:
    for agents in ({}, {"arbora": 0.6}, {"arbora": 0.6, "webui-assistant": 0.6}):
        engine.agents = agents
        assert (await _start(authority, "Hello")).route == ASSISTANT
    engine.workflows = {TICKET: 0.8}
    start = await _start(authority, "Which project?")
    assert start.graph is not None and start.graph.workflow_id == TICKET
    assert model.asked == 0


@pytest.mark.spec("ARBORA-A2A-R045.3")
async def test_a_stop_of_all_agents_asks_no_model(
    model: Model, authority: Authority, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def stopped(_session: Any) -> None:
        raise AgentStartRefused("agents_stopped")

    monkeypatch.setattr(authority, "require_allowed", stopped)
    with pytest.raises(AgentStartRefused):
        await _start(authority, ASKED)
    assert model.asked == 0


@pytest.mark.spec("ARBORA-A2A-R045.3")
async def test_a_request_that_came_twice_keeps_the_parts_of_its_run(
    model: Model, authority: Authority, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await _start(authority, ASKED)
    assert first.graph is not None
    stored = {
        "metadata": {
            "a2a_choice": first.choice,
            "a2a_route": first.route.model_dump(mode="json", by_alias=True),
            "a2a_graph": first.graph.record(),
        }
    }
    model.parts = [("x", "mail the list"), ("y", "read the logs")]
    looks: list[str] = []

    async def run_of_key(key: str) -> dict[str, Any] | None:
        # The other request stores its run while the model still thinks.
        looks.append(key)
        return stored if len(looks) > 1 else None

    monkeypatch.setattr(authority, "run_of_key", run_of_key)
    assert await _start(authority, ASKED) == first


@pytest.mark.spec("ARBORA-A2A-R045.3")
async def test_the_plan_shows_the_parts_and_starts_nothing(
    model: Model, authority: Authority
) -> None:
    with use_session(session()):
        shown = PlanShown.model_validate(await plan_shown(authority, ASKED))
    assert shown.choice.way == "parts" and model.asked == 1
    assert [step.agent_id for step in shown.graph.steps] == [
        MAILER,
        "fleet-ops",
        "forge",
        None,
    ]
    assert all(step.run_id is None for step in shown.graph.steps)


@pytest.mark.spec("ARBORA-A2A-R045", "ARBORA-BUILTIN-R097")
async def test_an_agent_that_needs_a_folder_is_chosen_for_nothing(
    engine: ChoosingEngine, model: Model, authority: Authority
) -> None:
    [coder] = FOLDER_AGENTS
    engine.agents = {coder: 0.7, "arbora": 0.2}
    start = await _start(authority, "Read the note")
    assert (start.route, start.graph) == (ASSISTANT, None)
    assert f"{coder}: it works only in the folder" in start.choice["reason"]
    # Nobody else speaks of the question, so no model is asked for its parts.
    assert model.asked == 0

    engine.agents = {coder: 0.7, MAILER: 0.4}
    engine.takes["read the logs"] = coder
    agents = _agents((await _start(authority, ASKED)).graph)
    assert (agents["part-1"], agents["part-2"]) == (MAILER, "arbora")
