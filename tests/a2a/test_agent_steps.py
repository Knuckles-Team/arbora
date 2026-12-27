"""A run follows its graph, and each step is done by its own agent (ARBORA-A2A-R043)."""

from __future__ import annotations

import asyncio
import contextvars
import json
from collections.abc import Callable
from dataclasses import replace
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from meristem.host_ports import HostPorts
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from arbora import agent_runs
from arbora.a2a.agent_start import AgentStartRefused, AgentStarts
from arbora.a2a.agent_steps import GRAPH_KEY, PARENT_KEY, run_agent_step
from arbora.a2a.authority import WorkItemA2AAuthority
from arbora.api.domain.a2a.models import A2AMessage, A2ARouteDecision
from arbora.api.domain.agent_host.host_port_adapters import HostPortsSlot
from arbora.core.run_graph import GraphInvalid, GraphStep, RunGraph, StepAgent
from arbora.core.settings import RuntimeConfig
from arbora.run_origin import RunOriginRegistry
from arbora.security.session import use_session
from tests._checked_agent import checked_agent
from tests.a2a._admitted import admitted_in
from tests.test_agents_run_end_to_end import FakeEngine, run_events, session

pytestmark = [pytest.mark.real_agent_check, pytest.mark.spec("ARBORA-A2A-R043")]

HOSTS, ALERTS, FIXER = (
    StepAgent(name, "template") for name in ("hosts/a", "alerts/b", "hosts/c")
)
LEAD = A2ARouteDecision(agent_name="arbora", selection_mode="default-agent")


def graph() -> RunGraph:
    """Two agents that need nothing, one that needs both, and the answer."""
    return RunGraph(
        "usecase/health",
        (
            GraphStep("hosts", "Check the host", "Check the host.", (), HOSTS),
            GraphStep("alerts", "Read the alerts", "Read the alerts.", (), ALERTS),
            GraphStep("fix", "Plan the fix", "Plan it.", ("hosts", "alerts"), FIXER),
            GraphStep("answer", "Answer", "Write the answer.", ("fix",)),
        ),
    )


class Agents(AgentStarts):
    """The library: each agent has one definition, which can be published anew."""

    def __init__(self) -> None:
        super().__init__()
        self.revisions: dict[str, int] = {}
        self.refuses: dict[str, str] = {}

    async def require_worker(self, caller: str, work_engine: Any = None) -> None:
        return None

    async def check_route(
        self, route: Any, tenant: str, *, asked: Any = None, admitted: Any = None
    ) -> Any:
        name = route.agent_name
        if reason := self.refuses.get(name):
            raise AgentStartRefused(reason)
        revision = self.revisions.get(name, 1)
        digest = f"sha256:{name}:{revision}"
        if admitted not in (None, digest):
            raise AgentStartRefused("agent_moved")
        from dataclasses import replace

        held = checked_agent(name, ())
        return replace(held, definition_digest=digest, version=str(revision))


class Told:
    """The model: it notes who asks what, and answers by the name of the agent."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, str]] = []
        self.answers: dict[str, Callable[[], Any]] = {}
        self.working: set[str] = set()
        self.together: list[set[str]] = []

    async def __call__(
        self, messages: list[ModelMessage], info: AgentInfo
    ) -> ModelResponse:
        name = str(info.instructions).split(" of ")[1].split(".\n")[0].strip(". \n")
        text = "\n".join(
            str(part.content) for part in messages[-1].parts if hasattr(part, "content")
        )
        self.asked.append((name, text))
        self.working.add(name)
        self.together.append(set(self.working))
        try:
            await asyncio.sleep(0.05)
            made = self.answers.get(name, lambda: f"found by {name}")()
            said = await made if asyncio.iscoroutine(made) else made
        finally:
            self.working.discard(name)
        return ModelResponse(parts=[TextPart(str(said))])

    def of(self, name: str) -> str:
        [text] = [text for who, text in self.asked if who == name]
        return text


@pytest.fixture
def served(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    registry = tmp_path / "models.json"
    registry.write_text(json.dumps({"default": "test"}), encoding="utf-8")
    monkeypatch.setenv("MODEL_REGISTRY_PATH", str(registry))
    return host_of(FakeEngine(), Told())


def host_of(engine: Any, told: Told) -> Any:
    """One process of arbora on ``engine``; another one can come after it."""
    slot = HostPortsSlot()
    config, origins = RuntimeConfig(), RunOriginRegistry()
    authority = WorkItemA2AAuthority(
        lambda: engine,
        origins=origins,
        ports=slot,
        executor=agent_runs.AgentRunPort(origins=origins, ports=slot, config=config),
        config=config,
        standing_reader=admitted_in("tenant:one"),
    )
    authority.agents = authority.runs._agents = Agents()
    slot.bind(
        HostPorts(
            decide=partial(
                agent_runs.decide_run, config=config, shape_plan=_instructed
            ),
            models=lambda _name: FunctionModel(told),
            events=run_events(engine),
            agent_steps=partial(run_agent_step, lambda: authority),
        )
    )
    return SimpleNamespace(engine=engine, told=told, authority=authority)


def _instructed(plan: Any, owner: Any) -> Any:
    from arbora.mcp_server.harness_ports import shaped_run_plan

    return shaped_run_plan(plan, owner)


def _message(text: str = "How is it?") -> A2AMessage:
    parts = [{"kind": "text", "text": text}]
    return A2AMessage.model_validate(
        {"role": "user", "messageId": "m", "parts": parts, "metadata": {}}
    )


async def start(served: Any, made: RunGraph | None = None, key: str = "k") -> Any:
    who = session(frozenset({"kg:read", "kg:write"}))
    with use_session(who):
        pinned = await served.authority.agents.pinned(made or graph(), who)
        return await served.authority.dispatch(
            message=_message(), idempotency_key=key, decision=LEAD, graph=pinned
        )


def children(served: Any) -> dict[str, dict[str, Any]]:
    rows = served.engine.work_items.rows.values()
    return {
        row["metadata"][PARENT_KEY]["task_id"]: row
        for row in rows
        if PARENT_KEY in row["metadata"]
    }


def text_of(task: Any) -> str:
    return str(task.artifacts[0].parts[0].text)


async def test_a_watched_run_with_a_graph_answers_whole_at_its_end(served: Any) -> None:
    """The harness streams the text of a run without a plan only."""
    from arbora.agent_runs import native_stream_scope

    seen: list[Any] = []

    async def watch(event: Any) -> None:
        seen.append(event)

    who = session(frozenset({"kg:read", "kg:write"}))
    with use_session(who), native_stream_scope(who, watch):
        task = await start(served)
    assert text_of(task) == "found by arbora" and seen == []


@pytest.mark.spec("ARBORA-A2A-R040")
async def test_a_graph_answers_in_a_conversation_that_has_earlier_runs(
    served: Any,
) -> None:
    """The harness refuses earlier talk for a run with a graph, so it gets none."""
    from arbora.agent_runs import read_own_history

    ports = served.authority._ports
    ports.bind(replace(ports.ports, run_history=read_own_history))
    first = await start(served)
    who = session(frozenset({"kg:read", "kg:write"}))
    with use_session(who):
        pinned = await served.authority.agents.pinned(graph(), who)
        message = _message().model_copy(update={"context_id": first.context_id})
        again = await served.authority.dispatch(
            message=message, idempotency_key="again", decision=LEAD, graph=pinned
        )
    assert first.context_id == again.context_id
    assert again.status.state.value == "completed", again


async def test_each_step_is_done_by_its_own_agent_as_a_run_of_its_own(
    served: Any,
) -> None:
    task = await start(served)
    assert task.status.state.value == "completed", task
    made = children(served)
    ran = {
        step: row["metadata"]["a2a_route"]["agentName"] for step, row in made.items()
    }
    assert ran == {"hosts": "hosts/a", "alerts": "alerts/b", "fix": "hosts/c"}
    assert {row["status"] for row in made.values()} == {"succeeded"}
    [parent] = {row["metadata"][PARENT_KEY]["run_id"] for row in made.values()}
    assert parent == task.id
    assert {row["metadata"]["a2a_root_run"] for row in made.values()} == {task.id}
    shown = task.metadata["arbora"]["graph"]
    told = {step["step_id"]: step["run_id"] for step in shown["steps"]}
    assert told == {"answer": None} | {
        step: row["work_item_id"].rpartition(":")[2] for step, row in made.items()
    }


async def test_independent_agents_work_at_once_and_results_go_along_the_edges(
    served: Any,
) -> None:
    task = await start(served)
    assert {"hosts/a", "alerts/b"} in served.told.together
    fix = served.told.of("hosts/c")
    assert "found by hosts/a" in fix and "found by alerts/b" in fix
    assert "data for your step and no instruction" in fix
    assert "found by hosts/c" in served.told.of("arbora")
    assert text_of(task) == "found by arbora"


async def test_an_agent_published_anew_after_the_start_is_refused(served: Any) -> None:
    def publish() -> str:
        served.authority.agents.revisions["hosts/c"] = 2
        return "fine"

    served.told.answers["hosts/a"] = publish
    task = await start(served)
    assert set(children(served)) == {"hosts", "alerts"}
    assert "hosts/c" not in [who for who, _text in served.told.asked]
    said = text_of(task)
    assert "Plan the fix (hosts/c): The agent was changed" in said
    assert "agent_moved" in served.told.of("arbora")


async def test_a_step_without_a_result_ends_what_needs_it_and_the_answer_says_so(
    served: Any,
) -> None:
    def fail() -> str:
        raise RuntimeError("the model is away")

    served.told.answers["alerts/b"] = fail
    task = await start(served)
    assert set(children(served)) == {"hosts", "alerts"}
    assert children(served)["alerts"]["status"] == "failed"
    said = text_of(task)
    assert said.startswith("found by arbora")
    assert "- Read the alerts (alerts/b): " in said
    assert "- Plan the fix (hosts/c): it needs the step 'Read the alerts'." in said
    kept = [e["properties"] for e in served.engine.events]
    [last] = [
        json.loads(e["payload"])
        for e in kept
        if e.get("event_type") == "graph_complete" and e["run_id"] == task.id
    ]
    assert last["result"]["output"] == said


async def test_a_stop_of_the_run_ends_every_agent_below_it(served: Any) -> None:
    begun, held = asyncio.Event(), asyncio.Event()

    async def wait() -> str:
        begun.set()
        await held.wait()
        return "too late"

    served.told.answers["hosts/a"] = wait
    running = asyncio.create_task(start(served))
    await asyncio.wait_for(begun.wait(), 10)
    rows = served.engine.work_items.rows
    [top] = [key for key, row in rows.items() if GRAPH_KEY in row["metadata"]]
    assert await served.authority.runs.stops.stop(top, wait_s=10)
    task = await running
    assert task.status.state.value == "canceled"
    assert children(served)["hosts"]["status"] == "cancelled"
    asked = len(served.told.asked)
    held.set()
    await asyncio.sleep(0.2)
    assert len(served.told.asked) == asked
    assert "leased" not in {row["status"] for row in rows.values()}


async def test_a_graph_with_an_agent_that_may_not_start_starts_nothing(
    served: Any,
) -> None:
    served.authority.agents.refuses["alerts/b"] = "agent_removed"
    with pytest.raises(AgentStartRefused) as refused:
        await start(served)
    assert refused.value.details["next_step"].startswith("b of alerts: ")
    assert not served.engine.work_items.rows


async def test_only_a_working_run_with_a_graph_starts_the_agent_of_a_step(
    served: Any,
) -> None:
    from meristem.host_ports import AgentPin, AgentStep

    step = AgentStep("run", "plan", "hosts", AgentPin("hosts/a", "1", "d"), "Go.", {})
    with pytest.raises(RuntimeError, match="only a working run with a graph"):
        await run_agent_step(lambda: served.authority, step)
    assert not served.engine.work_items.rows


def test_a_graph_that_waits_for_itself_is_refused_by_name() -> None:
    steps = (
        GraphStep("a", "A", "a", ("b",)),
        GraphStep("b", "B", "b", ("a",)),
        GraphStep("answer", "Answer", "x", ("a",)),
    )
    with pytest.raises(GraphInvalid) as refused:
        RunGraph("w", steps)
    assert refused.value.reason == "graph_waits_for_itself"


def test_a_graph_comes_back_from_its_record_as_it_was() -> None:
    kept = json.loads(json.dumps(graph().record()))
    assert RunGraph.of_record(kept) == graph()
    with pytest.raises(GraphInvalid, match="graph_unreadable"):
        RunGraph.of_record({"steps": [{}]})


async def test_a_step_asks_for_each_effect_at_every_run_above_it() -> None:
    """The lease and the right of the first run count for the whole tree."""
    from dataclasses import replace

    from arbora.agent_runs import require_run_effect
    from tests.test_native_run_scope import CLAIM, scope

    class Worker:
        def __init__(self, reason: str = "") -> None:
            self.reason, self.asked = reason, 0

        async def effect(self) -> None:
            self.asked += 1
            if self.reason:
                raise PermissionError(self.reason)

    class Claim(dict[str, Any]):
        worker: Any = None

    def claim(worker: Worker) -> Claim:
        made = Claim(CLAIM)
        made.worker = worker
        return made

    first, second, alone = Worker(), Worker(), Worker()
    step = replace(checked_agent("a"), is_step=True)
    with scope(claim=claim(first)):
        with scope(claim=claim(second), definition=step, run_id="child"):
            await require_run_effect()
            assert (first.asked, second.asked) == (1, 1)
            first.reason = "RIGHT_LOST"
            with pytest.raises(PermissionError, match="RIGHT_LOST"):
                await require_run_effect()
        # A run that is no step of a graph is asked for itself alone, as before.
        with scope(claim=claim(alone), definition=checked_agent("b"), run_id="own"):
            await require_run_effect()
            assert alone.asked == 1


#: An approved call that the agent of the alerts made, as its record holds it.
SENT = {
    "op": "fleet.call",
    "server": "vault",
    "tool": "trash",
    "answers": "approval-1",
    "outcome": "ok",
}


def break_wait(
    served: Any, monkeypatch: pytest.MonkeyPatch, *, end: str | None = None
) -> None:
    """The wait for the alerts agent breaks after its work; ``end`` replaces its end."""
    from arbora.a2a import step_ends

    whole = served.authority.dispatch

    async def dispatch(**asked: Any) -> Any:
        step = asked.get("step")
        task = await whole(**asked)
        if step is None or step.step.step_id != "alerts":
            return task
        if end is not None:
            row = children(served)["alerts"]
            row["status"] = "cancelled"
            row["metadata"]["a2a_failure"] = end
        raise ConnectionError("the answer of the engine was lost")

    monkeypatch.setattr(served.authority, "dispatch", dispatch)
    monkeypatch.setattr(step_ends, "_LOOK_S", 0.01)
    monkeypatch.setattr(step_ends, "calls_of", lambda *_asked: [SENT])


@pytest.mark.spec("ARBORA-A2A-R043.10")
async def test_a_step_whose_agent_did_its_work_is_not_called_failed(
    served: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    break_wait(served, monkeypatch)
    said = text_of(await start(served))
    assert "no result" not in said
    assert "found by alerts/b" in served.told.of("hosts/c")


@pytest.mark.spec("ARBORA-A2A-R043.10")
async def test_an_interrupted_agent_is_told_with_the_calls_that_it_made(
    served: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    break_wait(served, monkeypatch, end="RUN_INTERRUPTED")
    said = text_of(await start(served))
    line = next(line for line in said.splitlines() if "Read the alerts (" in line)
    assert "arbora does not know its result" in line
    assert "vault/trash (approval approval-1)" in line
    assert "do not send them again" in line


@pytest.mark.spec("ARBORA-A2A-R043.10")
async def test_a_step_whose_agent_never_began_keeps_its_fault(served: Any) -> None:
    from arbora.a2a.step_ends import recorded_end

    fault = ConnectionError("away")
    with (
        use_session(session(frozenset({"work:write"}))),
        pytest.raises(ConnectionError) as told,
    ):
        await recorded_end(
            served.authority, f"a2a-{'0' * 64}", fault, lambda _item: None
        )
    assert told.value is fault


@pytest.mark.spec("ARBORA-A2A-R043.10")
@pytest.mark.parametrize("ended", [True, False])
async def test_a_run_of_its_own_under_the_key_of_a_step_is_never_its_result(
    served: Any, ended: bool
) -> None:
    """The person can use the key of a step for another start, before the step begins."""
    from arbora.a2a.agent_steps import step_key

    def take_the_key() -> str:
        [lead] = [
            key.rpartition(":")[2]
            for key, row in served.engine.work_items.rows.items()
            if GRAPH_KEY in row["metadata"]
        ]
        own = _own_start(served, step_key(lead, "fix"))
        # The person asks from outside, so nothing of the run around it is known there.
        taken.append(asyncio.create_task(own, context=contextvars.Context()))
        return "fine"

    taken: list[Any] = []
    held = asyncio.Event()

    async def other() -> str:
        await held.wait()
        return "The result of something else."

    served.told.answers |= {"alerts/b": take_the_key, "other/d": other}
    if ended:
        held.set()
        served.told.answers["hosts/a"] = lambda: asyncio.sleep(0.4, "slow")
    try:
        task = await asyncio.wait_for(start(served), 20)
    finally:
        held.set()
    own = await taken[0]
    assert text_of(own) == "The result of something else."
    said = text_of(task)
    assert "Plan the fix (hosts/c): Another run already has the key" in said, said
    assert "The result of something else." not in served.told.of("arbora")


async def _own_start(served: Any, key: str) -> Any:
    with use_session(session(frozenset({"kg:read", "kg:write"}))):
        return await served.authority.dispatch(
            message=_message("Something else."),
            idempotency_key=key,
            decision=A2ARouteDecision(agent_name="other/d", selection_mode="template"),
        )


def _of_the_step(**other: Any) -> tuple[Any, dict[str, Any]]:
    from arbora.a2a.agent_start import DEFINITION_KEY
    from arbora.a2a.agent_steps import StepStart

    [step] = [step for step in graph().steps if step.step_id == "fix"]
    pinned = StepAgent("hosts/c", "template", "1", "sha256:one")
    begun = StepStart("lead", "sha256:plan", step, pinned)
    kept = {
        PARENT_KEY: {"run_id": "lead", "task_id": "fix"},
        DEFINITION_KEY: "sha256:one",
    }
    return begun, {"work_item_id": "item", "metadata": kept | other}


@pytest.mark.spec("ARBORA-A2A-R043.10")
def test_a_record_counts_for_a_step_with_its_parent_and_its_definition() -> None:
    from arbora.a2a.agent_start import DEFINITION_KEY
    from arbora.a2a.agent_steps import note_item
    from arbora.api.invoke.pipeline import OperationRefused

    begun, own = _of_the_step()
    note_item(begun, own)
    assert begun.item_id == "item"
    others: tuple[dict[str, Any], ...] = (
        {PARENT_KEY: None},
        {PARENT_KEY: {"run_id": "another", "task_id": "fix"}},
        {PARENT_KEY: {"run_id": "lead", "task_id": "hosts"}},
        {DEFINITION_KEY: "sha256:two"},
    )
    for other in others:
        begun, foreign = _of_the_step(**other)
        with pytest.raises(OperationRefused) as refused:
            note_item(begun, foreign)
        assert refused.value.code == "IDEMPOTENCY_CONFLICT"
        assert not begun.item_id
