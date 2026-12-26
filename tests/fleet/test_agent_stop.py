"""One act stops all agents, and a stop reaches a run in another process.

ARBORA-OPS-R022.2.36 and ARBORA-CAPACITY-R756.5.

The sessions here are stand-ins and no engine judges them: these tests prove the sequence and
no right. The rights are proven in ``tests/scenarios/test_agent_graph_real_boot.py``.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Iterator
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic_ai.models.function import FunctionModel

from arbora import work_items
from arbora.a2a import run_stop
from arbora.agent_runs import step_gate
from arbora.agent_stop import AgentStops
from arbora.api.domain.agent_host.agent_refusal import AgentStartRefused
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import agent_stop as ops
from arbora.api.ops.registry_factory import get_registry
from arbora.core.run_end import CANCELLED
from arbora.core.settings import RuntimeConfig
from arbora.fleet.gated_model import ModelDoor, current_run
from arbora.run_pauses import RunPauses
from arbora.security.session import use_session
from tests.a2a.test_agent_steps import children, served, start
from tests.fleet.test_run_pauses import DurableStore, _run
from tests.fleet.test_running_agents_read import _item
from tests.fleet.test_tree_pause import first_item, until
from tests.test_agents_run_end_to_end import FakeEngine, session

__all__ = ["served"]

pytestmark = pytest.mark.real_agent_check

STOP = pytest.mark.spec("ARBORA-OPS-R022.2.36")
ELSEWHERE = pytest.mark.spec("ARBORA-CAPACITY-R756.5")
SCOPES = frozenset({"kg:read", "kg:write"})


@pytest.fixture
def host(served: Any) -> Any:
    """The served graph of three agents, with the record of the stop in the engine."""
    stops = AgentStops(lambda: served.engine)
    pauses = RunPauses(served.authority.work_engine, poll_s=0.01, stops=stops)
    runs = served.authority.runs
    runs._pauses, runs.stops.everywhere = pauses, stops
    served.authority.agents.use_stops(stops)
    door = ModelDoor(None, pauses, current_run)
    ports = served.authority._ports
    ports.bind(
        replace(
            ports.ports,
            models=lambda name: door(name, FunctionModel(served.told)),
            step_gate=step_gate,
        )
    )
    return served


def _context(host: Any, *more: str) -> Any:
    who = session(SCOPES)
    return SimpleNamespace(
        caller=SimpleNamespace(session=who, effective_scopes=SCOPES | {*more}),
        services={"a2a": SimpleNamespace(authority=host.authority)},
    )


async def _call(context: Any, name: str, **params: Any) -> dict[str, Any]:
    op: Any = SimpleNamespace(id=f"agents.autonomy.{name}")
    return (await ops.handle_agent_stop(context, params, op))["value"]


def _two_that_wait(host: Any) -> Callable[[], bool]:
    """The first two agents never answer by themselves."""
    at_work: list[str] = []

    def work(name: str) -> Callable[[], Any]:
        async def answer() -> str:
            at_work.append(name)
            await asyncio.Event().wait()
            return name

        return answer

    for name in ("hosts/a", "alerts/b"):
        host.told.answers[name] = work(name)
    return lambda: len(at_work) == 2


@STOP
async def test_one_act_ends_the_tree_and_no_agent_starts_until_it_is_taken_back(
    host: Any,
) -> None:
    context = _context(host)
    both_work = _two_that_wait(host)
    running = asyncio.create_task(start(host))
    await until(both_work)
    state = await _call(context, "stop", reason="too many mails")
    assert state["own"]["stopped"] and not state["all"]["stopped"]
    assert state["own"]["by"] == "person:one"
    assert state["own"]["reason"] == "too many mails"
    task = await asyncio.wait_for(running, 10)
    assert task.status.state.value == "canceled"
    assert set(children(host)) == {"hosts", "alerts"} and len(host.told.asked) == 2

    before = len(host.engine.work_items.rows)
    with pytest.raises(AgentStartRefused) as refused:
        await start(host, key="again")
    assert refused.value.reason == "agents_stopped"
    assert len(host.engine.work_items.rows) == before

    host.told.answers.clear()
    assert not (await _call(context, "lift"))["own"]["stopped"]
    task = await asyncio.wait_for(start(host, key="later"), 10)
    assert task.status.state.value == "completed"


@STOP
async def test_a_long_model_request_in_another_process_ends_as_well(
    host: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run_stop, "WATCH_S", 0.05)
    monkeypatch.setattr("arbora.agent_stop.FRESH_S", 0.01)
    both_work = _two_that_wait(host)
    running = asyncio.create_task(start(host))
    await until(both_work)
    with use_session(session(SCOPES)):
        await AgentStops(lambda: host.engine).write(
            session(SCOPES), "own", stopped=True
        )
    task = await asyncio.wait_for(running, 10)
    assert task.status.state.value == "canceled" and len(host.told.asked) == 2


@pytest.fixture
def program(host: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    """``rlm.run`` as the door calls it, with a program that asks the model many times."""
    from arbora.api.ops import agents
    from arbora.api.ops.ports import PORTS_BINDING, OperationPorts

    door = ModelDoor(None, host.authority.runs._pauses, current_run)
    asked: list[int] = []

    async def run_rlm(_task: str, _text: str, **_ports: Any) -> dict[str, Any]:
        for number in range(1000):
            async with door._place("test"):
                asked.append(number)
                await asyncio.sleep(0.01)
        return {"ok": True, "result": "done"}

    monkeypatch.setattr("meristem.rlm.run_rlm", run_rlm)
    context: Any = _context(host)
    unbound = OperationPorts.unbound()
    context.services |= {
        PORTS_BINDING: replace(unbound, run_executors=lambda **_ports: object()),
        "run_origins": object(),
        "config": RuntimeConfig(),
    }
    context.client = _Client()

    async def call() -> Any:
        op = get_registry().get("rlm.run")
        assert op is not None
        request = {"action": "run", "task": "inspect", "input_text": "state"}
        with use_session(context.caller.session):
            return await agents.handle_rlm(context, {"request": request}, op)

    return SimpleNamespace(call=call, asked=asked, context=context)


class _Client:
    """What the control plane asks of the client of the engine."""

    def for_graph(self, _graph: str) -> _Client:
        return self

    @contextlib.contextmanager
    def use_verified_context(self, _context: Any) -> Iterator[None]:
        yield


@STOP
async def test_a_program_beside_the_runs_does_not_start_while_agents_are_stopped(
    host: Any, program: Any
) -> None:
    await _call(program.context, "stop")
    with pytest.raises(AgentStartRefused) as refused:
        await program.call()
    assert refused.value.reason == "agents_stopped" and not program.asked


@STOP
@pytest.mark.parametrize("elsewhere", [False, True])
async def test_a_program_that_works_ends_at_the_stop_of_all_agents(
    host: Any, program: Any, monkeypatch: pytest.MonkeyPatch, elsewhere: bool
) -> None:
    monkeypatch.setattr(run_stop, "WATCH_S", 0.05)
    monkeypatch.setattr("arbora.agent_stop.FRESH_S", 0.01)
    running = asyncio.create_task(program.call())
    await until(lambda: len(program.asked) > 2)
    if elsewhere:
        stops = AgentStops(lambda: host.engine)
        await stops.write(session(SCOPES), "own", stopped=True)
    else:
        await _call(program.context, "stop")
    with pytest.raises(AgentStartRefused) as refused:
        await asyncio.wait_for(running, 5)
    assert refused.value.reason == "agents_stopped"
    before = len(program.asked)
    await asyncio.sleep(0.1)
    assert len(program.asked) == before < 1000


@STOP
async def test_only_an_administrator_stops_everybody_and_takes_that_back(
    host: Any,
) -> None:
    person, admin = _context(host), _context(host, "ops:admin")
    for name in ("stop", "lift"):
        with pytest.raises(OperationRefused) as refused:
            await _call(person, name, scope="all")
        assert refused.value.code == "SCOPE_REQUIRED"
    await _call(admin, "stop", scope="all", reason="an incident")
    seen = (await _call(person, "state"))["all"]
    assert seen["stopped"] and seen["by"] is None and seen["reason"] is None
    # The own record says nothing about the one of the administrator.
    await _call(person, "lift")
    with pytest.raises(AgentStartRefused):
        await start(host)
    await _call(admin, "lift", scope="all")
    assert (await asyncio.wait_for(start(host), 10)).status.state.value == "completed"


@STOP
async def test_a_second_stop_keeps_the_first_and_a_restart_finds_it() -> None:
    engine = FakeEngine()
    who = session(SCOPES)
    first = await AgentStops(lambda: engine).write(
        who, "own", stopped=True, reason="one"
    )
    again = AgentStops(lambda: engine)
    assert await again.stopped(who)
    assert (
        await again.write(who, "own", stopped=True, reason="two")
        == first
        == await again.read(who, "own")
    )


@STOP
async def test_a_run_does_not_go_on_when_nobody_can_say_whether_it_may() -> None:
    def gone() -> Any:
        raise OSError("the engine is away")

    engine = SimpleNamespace(work_items=DurableStore([_item("w1", "alice", "running")]))
    run = SimpleNamespace(**{**vars(_run()), "session": session(SCOPES)})
    with pytest.raises(OSError):
        await RunPauses(lambda: engine, stops=AgentStops(gone)).hold(run)


@STOP
def test_only_a_person_stops_and_lifts_and_the_stop_asks_nothing() -> None:
    from arbora.api.invoke.attended import PERSON_ASKS
    from arbora.api.registry import Confirm, PrincipalRule

    made = {op.id.rsplit(".", 1)[1]: op for op in ops.operations()}
    assert set(made) == {"stop", "lift", "state"}
    for name in ("stop", "lift"):
        assert made[name].principals is PrincipalRule.HUMAN_UNDELEGATED
        assert made[name].only_a_person
    assert made["stop"].confirm is Confirm.NONE
    assert "agents.autonomy.stop" in PERSON_ASKS
    assert "agents.autonomy.lift" not in PERSON_ASKS


class _Refused(Exception):
    pass


class _Worker:
    def __init__(self, store: Any) -> None:
        self.work_items = store

    def refuse(self, reason: str) -> None:
        raise _Refused(reason)


@ELSEWHERE
@pytest.mark.parametrize("asked", ["w1", "w2"])
async def test_a_stop_from_another_process_is_seen_before_the_next_step(
    asked: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The stop of the first run or of the step itself stands on the first record."""
    monkeypatch.setattr(work_items, "_session", lambda: SimpleNamespace(tenant="t1"))
    store = DurableStore([_item(name, "alice", "running") for name in ("w1", "w2")])
    engine = SimpleNamespace(work_items=store)
    first, step, beside = (_run(name) for name in ("w1", "w2", "w3"))
    step.worker = beside.worker = _Worker(store)
    pauses = RunPauses(lambda: engine, poll_s=0.01)
    await pauses.hold(step, [first])
    assert work_items.write_pause(engine, "w1", paused=True)
    held = asyncio.create_task(pauses.hold(step, [first]))
    await asyncio.sleep(0.05)
    assert not held.done()
    assert work_items.note_stop(engine, "w1", item_id=asked)
    with pytest.raises(_Refused, match=CANCELLED):
        await asyncio.wait_for(held, 5)
    assert work_items.write_pause(engine, "w1", paused=False)
    if asked == "w2":
        await pauses.hold(beside, [first])


@ELSEWHERE
async def test_a_cancel_notes_the_stop_on_the_first_run_of_the_tree(
    host: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The process that gets the cancel does not work on the run itself."""
    both_work = _two_that_wait(host)
    running = asyncio.create_task(start(host))
    await until(both_work)
    here = dict(host.authority.runs.stops._runs)
    monkeypatch.setattr(host.authority.runs.stops, "_runs", {})
    try:
        step = children(host)["hosts"]
        monkeypatch.setattr(
            host.engine.work_items,
            "cancel",
            lambda **_asked: {"outcome": "in_flight"},
            raising=False,
        )
        with use_session(session(SCOPES)):
            task = await host.authority.cancel(
                step["work_item_id"].removeprefix("workitem:orchestrator:")
            )
        assert task.metadata["arbora"]["stopRequested"]
        rows = host.engine.work_items.rows
        noted = work_items.stops_of(rows[first_item(host)])
        assert set(noted) == {step["work_item_id"]}
    finally:
        for stop in here.values():
            stop.ask()
        await asyncio.wait_for(running, 10)
