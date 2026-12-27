"""A run that waits for its person outlives its process, and nothing else (ARBORA-PTE-R005.1).

The host dies while a call of the run waits. Another host leaves the run alone, or ends it,
or goes on with it from its checkpoint, by what became of the question.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.a2a import run_take_up
from arbora.a2a.run_notes import RunNotes
from arbora.a2a.run_waits import (
    RunWaits,
    WaitingPlaces,
    call_digest,
    let_go_when_cut,
    waiting_message,
)
from arbora.a2a.run_worker import RunWorkerRefused
from arbora.a2a.task_outputs import TaskOutputs
from arbora.a2a.task_projection import TaskProjection
from arbora.api.domain.a2a.models import A2ATaskState
from arbora.api.invoke.asked_questions import QuestionState
from arbora.core.run_bounds import ProgramLimits
from arbora.security.session import use_session
from arbora.work_items import (
    PAUSE_END_KEY,
    PAUSE_HOLD_KEY,
    PAUSE_KEY,
    RUN_HOLD_SECONDS,
    STOP_KEY,
    WAITS_KEY,
    waits_of,
)
from tests.a2a import test_checkpoint_resume_served as resume
from tests.a2a.test_operation_bridge import session

lenient_decode = resume.lenient_decode
pytestmark = pytest.mark.spec("ARBORA-PTE-R005.1")

QUESTION, OTHER = "action_approval:one", "action_approval:two"


class Questions:
    """The engine's word about each question; an error stands for an engine that is down."""

    def __init__(self, **states: Any) -> None:
        self.states = states
        self.asked: list[tuple[str, ...]] = []

    async def state(self, *asked: str) -> QuestionState | None:
        self.asked.append(asked)
        state = self.states["one" if asked[-1] == QUESTION else "two"]
        if isinstance(state, Exception):
            raise state
        return state


class World:
    """A run whose host died while it waited, and the host that finds it."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, questions: Questions) -> None:
        self.engine, self.store, self.checkpoints, self.clock = resume._world(
            monkeypatch
        )
        self.who = session(frozenset({"kg:read", "kg:write"}))
        self.questions = questions

    async def begun(self, *waits: str) -> dict[str, Any]:
        first = self.host("write")
        with use_session(self.who):
            await resume._interrupted_run(first)
        [row] = self.engine.work_items.rows.values()
        row["metadata"][WAITS_KEY] = dict.fromkeys(waits, call_digest("act", {}))
        self.clock.now = resume.START + RUN_HOLD_SECONDS + 1
        self.row = row
        return dict(row)

    def host(self, die_after: str | None = None) -> resume.Host:
        host = resume.Host(
            self.engine, self.store, self.checkpoints, die_after, self.clock
        )
        host.authority.questions = self.questions
        return host

    async def looked(self, host: resume.Host) -> list[str]:
        consumer = resume._consumer(
            host, self.engine, self.clock, self.who, resumes=False
        )
        return [one.outcome for one in await consumer.run_once()]


def _found(
    monkeypatch: pytest.MonkeyPatch,
    questions: Questions,
    before: Callable[[World], None] = lambda _world: None,
    waits: tuple[str, ...] = (QUESTION,),
) -> tuple[list[str], list[str], World]:
    """What the other host made of the run, and which steps it did."""
    world = World(monkeypatch, questions)

    async def scenario() -> tuple[list[str], list[str]]:
        await world.begun(*waits)
        before(world)
        host = world.host()
        return await world.looked(host), host.executor.effects

    outcomes, effects = asyncio.run(scenario())
    return outcomes, effects, world


@pytest.mark.parametrize(
    "state",
    [
        QuestionState.APPROVED,
        QuestionState.DENIED,
        QuestionState.EXPIRED,
        QuestionState.SENT,
        pytest.param(None, id="gone"),
    ],
)
def test_a_decided_question_lets_the_run_go_on_from_its_checkpoint(
    monkeypatch: pytest.MonkeyPatch, state: QuestionState | None
) -> None:
    outcomes, effects, world = _found(monkeypatch, Questions(one=state))
    # The two steps from before are not done again.
    assert (outcomes, effects) == (["resumed"], ["notify"])
    assert world.row["status"] == "succeeded"
    assert world.questions.asked[0][-2:] == (world.row["work_item_id"], QUESTION)


@pytest.mark.parametrize(
    ("states", "waits"),
    [
        pytest.param({"one": QuestionState.OPEN}, (QUESTION,), id="open"),
        pytest.param({"one": ConnectionError("down")}, (QUESTION,), id="not readable"),
        pytest.param(
            {"one": QuestionState.APPROVED, "two": QuestionState.OPEN},
            (QUESTION, OTHER),
            id="one of two",
        ),
    ],
)
def test_an_open_question_leaves_the_run_alone(
    monkeypatch: pytest.MonkeyPatch, states: dict[str, Any], waits: tuple[str, ...]
) -> None:
    outcomes, effects, world = _found(monkeypatch, Questions(**states), waits=waits)
    assert (outcomes, effects) == (["left"], [])
    assert world.row["status"] == "leased"


def _note_stop(world: World) -> None:
    world.row["metadata"][STOP_KEY] = {world.row["work_item_id"]: 1}


def _stop_all(world: World) -> None:
    """The person stopped all agents, also from another process."""

    class _Stopped:
        async def stopped_for(self, _tenant: str, _person: str) -> bool:
            return True

    begun = world.host

    def host(die_after: str | None = None) -> resume.Host:
        made = begun(die_after)
        made.authority.runs._pauses.stops = _Stopped()
        return made

    world.host = host  # type: ignore[method-assign]


@pytest.mark.parametrize("stop", [_note_stop, _stop_all])
@pytest.mark.parametrize("state", [QuestionState.OPEN, QuestionState.APPROVED])
def test_a_stop_ends_a_waiting_run_before_any_answer_counts(
    monkeypatch: pytest.MonkeyPatch, stop: Any, state: QuestionState
) -> None:
    outcomes, effects, world = _found(monkeypatch, Questions(one=state), stop)
    assert (outcomes, effects) == (["interrupted"], [])
    assert world.row["status"] == "cancelled"


def test_a_yes_does_not_replace_the_rights_of_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def revoke(world: World) -> None:
        world.store.revoke(world.row["metadata"]["delegation_id"])

    questions = Questions(one=QuestionState.APPROVED)
    outcomes, effects, world = _found(monkeypatch, questions, revoke)
    assert (outcomes, effects) == (["failed"], [])
    assert world.row["status"] == "cancelled"


def test_only_one_host_goes_on_with_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    world = World(monkeypatch, Questions(one=QuestionState.APPROVED))

    async def scenario() -> tuple[list[str], list[str]]:
        await world.begun(QUESTION)
        hosts = [world.host(), world.host()]
        found = await asyncio.gather(*(world.looked(host) for host in hosts))
        return sorted(sum(found, [])), sum((h.executor.effects for h in hosts), [])

    outcomes, effects = asyncio.run(scenario())
    assert effects == ["notify"]
    assert outcomes.count("resumed") == 1, outcomes


def test_a_pause_comes_before_the_question(monkeypatch: pytest.MonkeyPatch) -> None:
    def pause(world: World) -> None:
        world.row["metadata"][PAUSE_KEY] = {world.row["work_item_id"]: 1}

    questions = Questions(one=QuestionState.APPROVED)
    outcomes, effects, _world = _found(monkeypatch, questions, pause)
    assert (outcomes, effects) == (["left"], [])


def test_a_waiting_run_never_begins_anew() -> None:
    """Its done calls stand in its checkpoint, so a resume may not start it from nothing."""
    item = {
        "work_item_id": "a",
        "status": "leased",
        "lease_expires_at_ms": 1,
        "metadata": {PAUSE_END_KEY: {"a": 5}, PAUSE_HOLD_KEY: {"a": 1}},
    }
    assert run_take_up._was_left_in_pause(item)
    waiting = {**item["metadata"], WAITS_KEY: {QUESTION: "digest"}}  # type: ignore[dict-item]
    assert not run_take_up._was_left_in_pause({**item, "metadata": waiting})


def test_nobody_but_the_worker_writes_what_a_run_waits_for(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Neither a pause of the person nor the start of a run can set the note."""
    notes = RunNotes(object(), submitter="alice", tenant="acme")
    changed = {"expected_metadata": {}, "set_metadata": {WAITS_KEY: {QUESTION: "x"}}}
    with pytest.raises(RunWorkerRefused):
        notes.cas_metadata(tenant="acme", work_item_id="a", **changed)

    message = resume._message().model_copy(
        update={"metadata": {WAITS_KEY: {QUESTION: "x"}}}
    )
    monkeypatch.setattr(resume, "_message", lambda: message)
    world = World(monkeypatch, Questions())

    async def started() -> None:
        with use_session(world.who):
            await resume._interrupted_run(world.host("write"))

    asyncio.run(started())
    [row] = world.engine.work_items.rows.values()
    assert waits_of(row) == {}


@pytest.mark.spec("ARBORA-A2A-R001.2.2.4")
async def test_an_arbora_that_ends_gives_up_the_hold_of_its_run() -> None:
    """The next one looks at the run at once, and not only after the time of a hold."""
    renewed: list[dict[str, Any]] = []

    def renew(**asked: Any) -> dict[str, Any]:
        renewed.append(asked)
        return {"renewed": True}

    engine = SimpleNamespace(work_items=SimpleNamespace(renew=renew))
    claim = {
        "lease_holder_ref": "w",
        "lease_epoch": 1,
        "fencing_token": 1,
    }
    begun = asyncio.Event()

    async def works() -> None:
        async with let_go_when_cut(engine, "a", claim):
            begun.set()
            await asyncio.Event().wait()

    with use_session(session(frozenset({"kg:read", "kg:write"}))):
        run = asyncio.create_task(works())
    await begun.wait()
    assert renewed == []
    run.cancel()
    with pytest.raises(asyncio.CancelledError):
        await run
    assert [one["lease_ms"] for one in renewed] == [1]


def test_only_so_many_programs_wait_in_their_place() -> None:
    places = WaitingPlaces()
    with places.one_of(1) as first, places.one_of(1) as second:
        assert (first, second) == (True, False)
    with places.one_of(1) as again:
        assert again


def test_a_call_is_known_again_by_what_it_says() -> None:
    call = {"op": "fleet.call", "params": {"count": 0}}
    assert call_digest("act", call) == call_digest("act", {**call, "intent": ""})
    assert call_digest("act", call) != call_digest("act", {**call, "params": {}})
    assert call_digest("act", call) != call_digest("write", call)


async def test_a_waiting_run_names_its_page_also_in_plain_text() -> None:
    """A client that shows only text would otherwise show an answer without words."""
    sent: list[Any] = []

    async def publish(draft: dict[str, Any], _notes: Any) -> None:
        sent.append(draft)

    waits = RunWaits(
        publish,
        task_id="task-1",
        context_id="c-1",
        limits=ProgramLimits(),
        places=WaitingPlaces(),
    )
    await waits.begun("action_approval:1", "run_code", {})
    said, shown = sent[0]["message"]["parts"]
    page = "/console/approve/action_approval:1"
    assert page in said["text"]
    assert shown["data"]["approvals"] == [
        {"approvalId": "action_approval:1", "page": page}
    ]


@pytest.mark.parametrize("status", ["running", "succeeded"])
def test_the_task_of_a_waiting_run_says_the_same_as_its_event(status: str) -> None:
    """Who asked for the answer at once reads no event."""
    projection = TaskProjection(
        work_item_id=lambda task_id: task_id,
        engine=lambda *_args, **_options: None,
        outputs=TaskOutputs(),
    )
    waits = {"action_approval:1": "digest"}
    task_id, context_id = "work-item:" + "1" * 64, "a2a-context-" + "2" * 64
    notes = {"a2a_context_id": context_id, WAITS_KEY: waits}
    task = projection._project({"status": status, "metadata": notes}, task_id=task_id)
    waiting = status == "running"
    said = waiting_message(waits, task_id, context_id) if waiting else None
    assert task.status.message == said
    assert (task.status.state is A2ATaskState.INPUT_REQUIRED) is waiting
