"""The plan that a person was shown is the plan that starts (ARBORA-A2A-R045.5)."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest

from arbora.a2a.agent_start import AgentStartRefused
from arbora.a2a.choice import CHOICE_KEY, Start, plan_shown, start_of
from arbora.a2a.question_parts import PartsUnusable
from arbora.a2a.shown_plans import ShownPlans
from arbora.api.errors import ArboraErrorCode, _projected_details
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.invoke.plan import PLAN_TTL_MS
from arbora.api.ops.agents import ChoiceMade, PlanShown
from arbora.core.a2a_errors import A2AIdempotencyConflict
from arbora.core.tree_budget import Amount
from arbora.security.session import use_session
from tests.a2a._choosing_engine import ChoosingEngine
from tests.a2a.test_agent_steps import session
from tests.a2a.test_choice_of_agents import (
    ASSISTANT,
    MAILER,
    TICKET,
    Authority,
    _message,
    engine,
)
from tests.a2a.test_split_question import ASKED, Model, authority, model

__all__ = ["authority", "engine", "model"]

pytestmark = pytest.mark.spec("ARBORA-A2A-R045.5")


class Clock:
    now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(authority: Authority) -> Clock:
    made = Clock()
    authority.plans = ShownPlans(lambda: authority.kept, clock=made)
    return made


async def _shown(authority: Authority, text: str = ASKED) -> dict[str, Any]:
    with use_session(session()):
        shown = await plan_shown(authority, text)
    return PlanShown.model_validate(shown).model_dump(mode="json")


async def _begin(
    authority: Authority, plan: Any, text: str = ASKED, who: Any = None, key: str = "k"
) -> Start:
    with use_session(who or session()):
        message = _message(text)
        return await start_of(authority, message, ASSISTANT, None, key, plan)


async def _refusal(authority: Authority, plan: Any, **more: Any) -> AgentStartRefused:
    with pytest.raises(AgentStartRefused) as refused:
        await _begin(authority, plan, **more)
    told = _projected_details(
        ArboraErrorCode(refused.value.code), refused.value.details
    )
    # Every door passes on why, and how the person gets a new plan.
    assert told["reason"] == refused.value.reason
    assert "agents.plan" in told["next_step"]
    return refused.value


async def test_the_plan_that_was_shown_starts_though_a_model_would_split_again(
    model: Model, authority: Authority
) -> None:
    shown = await _shown(authority)
    model.parts = [("one", "mail the list"), ("two", "compare both", "one")]
    start = await _begin(authority, shown["plan"])
    assert start.graph is not None and model.asked == 1
    assert [
        (step.step_id, list(step.after), step.agent.agent_id if step.agent else None)
        for step in start.graph.steps
    ] == [
        (step["step_id"], step["after"], step["agent_id"])
        for step in shown["graph"]["steps"]
    ]
    made = ChoiceMade.model_validate(start.choice)
    assert made.plan == shown["plan"]
    assert made.model_dump(exclude={"plan"}) == {
        name: value for name, value in shown["choice"].items() if name != "plan"
    }
    # Without the reference the question is planned anew, once, and the run says how.
    other = await _begin(authority, None, key="another")
    assert model.asked == 2 and other.graph != start.graph
    assert "plan" not in other.choice


@pytest.mark.spec("ARBORA-A2A-R043.4")
async def test_what_the_split_used_goes_to_the_run_that_starts(
    engine: ChoosingEngine, model: Model, authority: Authority
) -> None:
    used = Amount(tokens=70, cost_micros=5, seconds=1.5)
    model.used = used
    shown = await _shown(authority)
    assert (await _begin(authority, shown["plan"])).part()["early"] == used
    # Asked anew, the second split is what counts; a choice without a model used nothing.
    assert (await _begin(authority, None, key="again")).used == used
    model.fault = PartsUnusable("nothing")
    assert (await _begin(authority, None, key="failed")).used == used
    engine.workflows = {TICKET: 0.8}
    assert "early" not in (await _begin(authority, None, key="flow")).part()


async def test_a_stored_workflow_and_a_single_agent_start_as_shown(
    engine: ChoosingEngine, model: Model, authority: Authority
) -> None:
    engine.workflows = {TICKET: 0.8}
    flow = await _shown(authority)
    engine.workflows, model.parts = {}, [("all", ASKED)]
    alone = await _shown(authority)
    engine.agents = {}
    nobody = await _shown(authority, "Hello there")

    engine.workflows, engine.agents = {"usecase/other": 0.9}, {"forge": 0.9}
    started = await _begin(authority, flow["plan"])
    assert started.graph is not None and started.graph.workflow_id == TICKET
    started = await _begin(authority, alone["plan"])
    assert started.graph is None and started.route.agent_name == MAILER
    # The run is held to the revision that was shown.
    assert (started.route.selection_mode, started.admitted) == ("template", "sha256:1")
    started = await _begin(authority, nobody["plan"], "Hello there")
    assert (started.route, started.graph) == (ASSISTANT, None)


@pytest.mark.parametrize("agent", [MAILER, "forge"])
async def test_a_plan_with_a_changed_or_blocked_agent_starts_nothing(
    model: Model, authority: Authority, agent: str
) -> None:
    plan = (await _shown(authority))["plan"]
    authority.revisions[agent] = "2"
    refused = await _refusal(authority, plan)
    assert (refused.reason, refused.agent) == ("plan_agent_changed", agent)
    told = _projected_details(ArboraErrorCode(refused.code), refused.details)[
        "next_step"
    ]
    assert all(word in told for word in agent.split("/"))

    authority.blocked[agent] = "agent_removed"
    assert (await _refusal(authority, plan)).reason == "plan_agent_gone"
    # An agent that can not be checked now is neither; the same plan can start later.
    authority.blocked[agent] = "agent_check_unavailable"
    with pytest.raises(AgentStartRefused, match="UNAVAILABLE"):
        await _begin(authority, plan)
    authority.blocked, authority.revisions = {}, {}
    assert (await _begin(authority, plan)).graph is not None and model.asked == 1


async def test_a_plan_with_something_missing_has_no_reference(
    authority: Authority,
) -> None:
    authority.blocked["forge"] = "agent_removed"
    shown = await _shown(authority)
    assert len(shown["missing"]) == 1 and shown["missing"][0].startswith("forge: ")
    assert (shown["plan"], shown["expires_at_ms"]) == (None, None)
    assert authority.kept.rows == {}


async def test_only_the_person_who_saw_a_plan_starts_it_and_only_for_its_words(
    authority: Authority, clock: Clock
) -> None:
    plan = (await _shown(authority))["plan"]
    actor = replace(session().actor, actor_id="person:other")
    other = replace(session(), actor=actor)
    assert (await _refusal(authority, plan, who=other)).reason == "plan_not_found"
    for unknown in ("x", plan[:-1] + ("0" if plan[-1] != "0" else "1")):
        assert (await _refusal(authority, unknown)).reason == "plan_not_found"
    with pytest.raises(OperationRefused, match="INVALID_ARGUMENT"):
        await _begin(authority, plan, "Something else")
    clock.now += PLAN_TTL_MS / 1000
    assert (await _refusal(authority, plan)).reason == "plan_expired"
    # The next plan clears the one that is over.
    await _shown(authority)
    assert len(authority.kept.rows) == 1


async def test_a_plan_goes_with_no_other_name(authority: Authority) -> None:
    plan = (await _shown(authority))["plan"]
    named = ASSISTANT.model_copy(
        update={"agent_name": "forge", "selection_mode": "named-agent"}
    )
    with (
        use_session(session()),
        pytest.raises(OperationRefused, match="INVALID_ARGUMENT"),
    ):
        await start_of(authority, _message(ASKED), named, None, "k", plan)


async def test_a_repeated_start_is_the_same_run_and_another_plan_is_a_conflict(
    authority: Authority, clock: Clock
) -> None:
    plan = (await _shown(authority))["plan"]
    first = await _begin(authority, plan)
    assert first.graph is not None
    authority.runs["k"] = {
        "metadata": {
            CHOICE_KEY: first.choice,
            "a2a_route": first.route.model_dump(mode="json", by_alias=True),
            "a2a_graph": first.graph.record(),
        }
    }
    # The run has begun, so neither the end of the plan nor a changed agent matters.
    clock.now += PLAN_TTL_MS
    authority.revisions["forge"] = "2"
    assert await _begin(authority, plan) == first
    for another in (None, "agent_plan:x"):
        with pytest.raises(A2AIdempotencyConflict):
            await _begin(authority, another)
