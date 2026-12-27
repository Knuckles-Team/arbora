"""A person stops their own working run: no later effect, and the run ends as cancelled."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from arbora import agent_runs, work_items
from arbora.a2a import run_control
from arbora.a2a.agent_start import ROOT_KEY
from arbora.a2a.event_log import FAILURE_KEY
from arbora.a2a.run_lifecycle import _renew_hold
from arbora.a2a.run_stop import RunStops
from arbora.a2a.run_worker import (
    CANCELLED,
    TAKEN_OVER,
    RunWorkerRefused,
    lease_kept,
)
from arbora.core.agent_names import OWN_WORK_SCOPE
from arbora.security.session import use_session
from tests.a2a.test_operation_bridge import session
from tests.a2a.test_person_runs import (
    ACTIVE,
    CALLER,
    ITEM,
    TASK,
    Door,
    Events,
    authority_of,
    work,
)
from tests.a2a.test_run_worker import Engine, claimed, worker

pytestmark = pytest.mark.spec("ARBORA-OPS-R021.4.5.1.2.1")


class Waiting:
    """An agent in a model request that never answers, with a tool call behind it."""

    def __init__(self, *, stubborn: bool = False) -> None:
        self.asked, self.free = asyncio.Event(), asyncio.Event()
        self.tools, self.stubborn = 0, stubborn

    async def execute_agent(self, request: Any, *, session: Any) -> Any:
        self.asked.set()
        try:
            await self.free.wait()
        except asyncio.CancelledError:
            if not self.stubborn:
                raise
            await asyncio.wait_for(self.free.wait(), 10)
        await agent_runs.require_run_effect()
        self.tools += 1
        return SimpleNamespace(run_id=request.run_id, output="hello", usage=None)


class WorkedDoor(Door):
    """An item that a worker holds: a cancel is noted and keeps the lease."""

    def _cancel(self, **fields: Any) -> dict[str, Any]:
        if self.row["status"] == "leased":
            return {"outcome": "in_flight"}
        return super()._cancel(**fields)


class OwnDoor(WorkedDoor):
    """The one identity of a host without sign-in: the run needs no other worker."""

    def run_worker(self, standing: Any, submitter: str = "bea") -> Any:
        return None

    @property
    def work_items(self) -> Any:
        process = super().run_worker(lambda _who: None)._door

        def claim(request: dict[str, Any]) -> dict[str, Any]:
            return self._claim({**request, "expected_submitter": "bea"})

        own = {**vars(process), "cancel": self._cancel, "claim": claim}
        return SimpleNamespace(**own)


def _shown(item: dict[str, Any], *, task_id: str) -> Any:
    return SimpleNamespace(
        id=task_id, status=item["status"], metadata={"arbora": {}}, item=item
    )


async def _cancelled_while_waiting(
    door: Door, agent: Waiting, monkeypatch: pytest.MonkeyPatch
) -> tuple[Any, Events, asyncio.Task[Any]]:
    events = Events()
    authority = authority_of(door, agent, lambda: ACTIVE, events)
    monkeypatch.setattr(authority, "project_held", _shown)

    def own_item(_task_id: str, scope: str) -> dict[str, Any]:
        authority._session(scope)  # refuses what the basic role does not hold
        return door.get()

    monkeypatch.setattr(authority, "_authorized_item", own_item)
    run = asyncio.create_task(work(authority, door))
    await asyncio.wait_for(agent.asked.wait(), 10)
    with use_session(CALLER):
        answer = await asyncio.wait_for(authority.cancel(TASK), 10)
    return answer, events, run


@pytest.mark.parametrize("door", [WorkedDoor, OwnDoor])
async def test_a_cancel_during_a_model_request_lets_no_later_tool_call_through(
    door: type[Door], monkeypatch: pytest.MonkeyPatch
) -> None:
    at, agent = door(), Waiting()
    answer, events, run = await _cancelled_while_waiting(at, agent, monkeypatch)
    await asyncio.wait_for(run, 10)
    assert agent.tools == 0
    assert at.log == ["claim", "commit:cancelled"]
    assert answer.status == "cancelled"
    assert "stopRequested" not in answer.metadata["arbora"]
    assert [state for state, *_ in events.seen] == ["working", "canceled"]
    assert FAILURE_KEY not in at.row["metadata"]


async def test_a_run_that_does_not_end_in_time_reads_as_told_to_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run_control, "_STOP_WAIT_SECONDS", 0.01)
    door, agent = WorkedDoor(), Waiting(stubborn=True)
    answer, _events, run = await _cancelled_while_waiting(door, agent, monkeypatch)
    assert answer.metadata["arbora"]["stopRequested"] is True
    assert answer.status == "leased"
    agent.free.set()
    await asyncio.wait_for(run, 10)
    assert agent.tools == 0
    assert door.log == ["claim", "person writes", "commit:cancelled"]


async def test_a_run_without_a_worker_that_ignores_its_stop_has_no_effect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(run_control, "_STOP_WAIT_SECONDS", 0.01)
    door, agent = OwnDoor(), Waiting(stubborn=True)
    _answer, _events, run = await _cancelled_while_waiting(door, agent, monkeypatch)
    agent.free.set()
    await asyncio.wait_for(run, 10)
    assert agent.tools == 0
    assert door.log == ["claim", "process writes", "commit:cancelled"]


async def test_a_body_that_returns_after_its_stop_did_not_succeed() -> None:
    with RunStops().working(ITEM, None) as stop:
        with pytest.raises(RunWorkerRefused, match=CANCELLED):
            async with stop.stoppable():
                stop.ask()
    await agent_runs.require_run_effect()


async def test_a_cancel_in_another_process_takes_effect_with_the_next_renewal() -> None:
    engine = Engine()
    at = worker(engine)
    with use_session(CALLER):
        claim = claimed(at)
    engine.renew = lambda **_f: {"renewed": True, "cancel_requested": True}  # type: ignore[method-assign,assignment]

    async def due(_seconds: float) -> None:
        await asyncio.sleep(0)

    def renew() -> None:
        with use_session(CALLER):
            work_items.heartbeat(at, ITEM, claim, lease_ttl_s=30)

    with pytest.raises(RunWorkerRefused, match=CANCELLED):
        async with lease_kept(at, renew, lease_s=30, sleep=due):
            await asyncio.wait_for(asyncio.Event().wait(), 10)
    with pytest.raises(RunWorkerRefused, match=CANCELLED):
        at.require_effect()
    with use_session(CALLER):
        with pytest.raises(RunWorkerRefused, match=CANCELLED):
            work_items.commit_result(at, ITEM, claim, outcome="succeeded")
        work_items.commit_result(at, ITEM, claim, outcome="cancelled")
    assert engine.log == ["claim:w", "commit:cancelled"]


@pytest.mark.spec("ARBORA-CAPACITY-R756.5")
@pytest.mark.parametrize(
    ("answer", "reason"),
    [
        ({"renewed": True, "cancel_requested": True}, CANCELLED),
        ({"renewed": False}, TAKEN_OVER),
    ],
)
def test_a_run_of_the_process_itself_heeds_the_same_renewal(
    answer: dict[str, bool], reason: str
) -> None:
    """Without sign-in no worker stands between the run and the engine."""
    engine: Any = SimpleNamespace(work_items=SimpleNamespace(renew=lambda **_f: answer))
    claim = {"lease_holder_ref": "w", "lease_epoch": 1, "fencing_token": 1}
    with use_session(CALLER), pytest.raises(RunWorkerRefused, match=reason):
        _renew_hold(engine, ITEM, claim, 120)


async def test_a_run_whose_work_is_over_keeps_its_outcome() -> None:
    engine, stops = Engine(), RunStops()
    at = worker(engine)
    with use_session(CALLER):
        claim = claimed(at)
    with stops.working(ITEM, at) as stop:
        async with stop.stoppable():
            at.require_effect()
        stop.ask()
        with use_session(CALLER):
            work_items.commit_result(at, ITEM, claim, outcome="succeeded")
    assert engine.log == ["claim:w", "commit:succeeded"]
    assert await stops.stop(ITEM, wait_s=1) is False


async def test_a_stop_before_the_work_begins_lets_nothing_begin() -> None:
    stops, begun = RunStops(), False
    with stops.working(ITEM, None) as stop:
        stop.ask()
        with pytest.raises(RunWorkerRefused, match=CANCELLED):
            async with stop.stoppable():
                begun = True
    assert not begun


@pytest.mark.spec("ARBORA-CAPACITY-R756.6")
@pytest.mark.parametrize(("scopes", "read"), [({"ops:admin"}, ["a2a-first"]), ({}, [])])
def test_the_first_run_of_a_step_is_read_by_its_run_id(
    scopes: set[str], read: list[str]
) -> None:
    """The engine names the item of a planned run, so its run id is no name of a task."""
    asked: list[str] = []
    first = {"metadata": {"a2a_owner_ref": "owner:other"}}

    class Runs:
        native_runs = True

        def _session(self, _scope: str) -> Any:
            return session(frozenset({OWN_WORK_SCOPE, *scopes}))

        def work_engine(self) -> Any:
            return SimpleNamespace(run_notes=lambda: "as the process")

        def _admitted_item(self, engine: Any, _session: Any, run_id: str) -> Any:
            assert engine == "as the process"
            asked.append(run_id)
            return first

        def _owned(self, item: Any, owner: str) -> bool:
            return bool(item["metadata"]["a2a_owner_ref"] == owner)

    step = {"metadata": {ROOT_KEY: "a2a-first"}}
    found = run_control._first_of(Runs(), step, own=False)
    assert (asked, found) == (read, first if read else None)
