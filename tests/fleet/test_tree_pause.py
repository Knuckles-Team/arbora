"""A pause of a run holds everything below it (ARBORA-CAPACITY-R756.1).

The sessions here are stand-ins and no engine judges them: these tests prove the sequence and
no right. The rights are proven in ``tests/scenarios/test_agent_graph_real_boot.py``.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic_ai.models.function import FunctionModel

from arbora import work_items
from arbora.a2a.agent_steps import GRAPH_KEY
from arbora.agent_runs import step_gate
from arbora.core.run_graph import PARENT_KEY
from arbora.core.settings import RuntimeConfig
from arbora.fleet.gated_model import ModelDoor, current_run
from arbora.fleet.running_agents import project
from arbora.run_pauses import PausedTooLong, RunPauses
from arbora.security.session import use_session
from tests.a2a.test_agent_steps import children, host_of, served, start, text_of
from tests.fleet.test_run_pauses import DurableStore, _run, _waits
from tests.fleet.test_running_agents_read import _item
from tests.test_agents_run_end_to_end import session

__all__ = ["served"]

pytestmark = [
    pytest.mark.real_agent_check,
    pytest.mark.spec("ARBORA-CAPACITY-R756.1"),
]

TENANT = "t1"
WHO = session(frozenset({"kg:read", "kg:write"}))


@pytest.fixture
def tree(served: Any) -> Any:
    """The served graph of three agents, whose pauses are read often."""
    return with_pauses(served)


def with_pauses(served: Any) -> Any:
    pauses = RunPauses(served.authority.work_engine, poll_s=0.01)
    served.authority.runs._pauses = pauses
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


def first_item(served: Any) -> str:
    rows = served.engine.work_items.rows
    [top] = [key for key, row in rows.items() if GRAPH_KEY in row["metadata"]]
    return str(top)


def pause(served: Any, paused: bool = True, item_id: str = "") -> None:

    with use_session(WHO):
        assert work_items.write_pause(
            served.engine, first_item(served), paused=paused, item_id=item_id
        )


async def until(true: Callable[[], bool]) -> None:
    async with asyncio.timeout(10):
        while not true():
            await asyncio.sleep(0.01)


@asynccontextmanager
async def paused_while_two_work(tree: Any) -> AsyncIterator[asyncio.Task[Any]]:
    """The first two agents work when the pause comes; then both come to their end."""
    at_work, go = [], asyncio.Event()

    def work(name: str) -> Callable[[], Any]:
        async def answer() -> str:
            at_work.append(name)
            await go.wait()
            return f"found by {name}"

        return answer

    for name in ("hosts/a", "alerts/b"):
        tree.told.answers[name] = work(name)
    running = asyncio.create_task(start(tree))
    try:
        await until(lambda: len(at_work) == 2)
        pause(tree)
        go.set()
        await until(
            lambda: (
                [row["status"] for row in children(tree).values()] == ["succeeded"] * 2
            )
        )
        yield running
    finally:
        running.cancel()
        await asyncio.wait({running})


async def test_a_paused_tree_begins_nothing_new_and_goes_on_after_the_resume(
    tree: Any,
) -> None:
    async with paused_while_two_work(tree) as running:
        assert await _waits(running)
        assert set(children(tree)) == {"hosts", "alerts"}
        assert len(tree.told.asked) == 2
        pause(tree, paused=False)
        task = await asyncio.wait_for(running, 10)
    assert text_of(task) == "found by arbora"
    asked = sorted(name for name, _text in tree.told.asked)
    assert asked == ["alerts/b", "arbora", "hosts/a", "hosts/c"]


async def test_a_stop_wins_over_the_pause(tree: Any) -> None:
    async with paused_while_two_work(tree) as running:
        stops = tree.authority.runs.stops
        assert await stops.stop(first_item(tree), wait_s=10)
        task = await asyncio.wait_for(running, 10)
    assert task.status.state.value == "canceled"
    assert set(children(tree)) == {"hosts", "alerts"} and len(tree.told.asked) == 2


async def test_a_pause_that_nobody_ends_ends_the_tree_and_says_why(
    tree: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    ended: list[str | None] = []

    async def published(*_ids: Any, **event: Any) -> None:
        if event.get("final"):
            ended.append(event.get("failure"))

    monkeypatch.setattr(tree.authority.runs, "_publish", published)
    async with paused_while_two_work(tree) as running:
        tree.authority.runs._pauses._max_s = 0.05
        task = await asyncio.wait_for(running, 10)
    assert task.status.state.value == "failed"
    assert ended == [None, None, "PAUSED_TOO_LONG"]
    assert set(children(tree)) == {"hosts", "alerts"}


class Link:
    """The engine as one process of arbora reaches it; a dead process reaches nothing."""

    def __init__(self, engine: Any) -> None:
        self._engine, self.dead = engine, False

    def __getattr__(self, name: str) -> Any:
        if self.dead:
            raise ConnectionError("this process is gone")
        return getattr(self._engine, name)


def _holds_pass(tree: Any) -> None:
    """Nobody renews the holds of the dead process, so they end."""
    for row in tree.engine.work_items.rows.values():
        row["lease_expires_at_ms"] = int(time.time() * 1000) - 1


@asynccontextmanager
async def restarted_in_the_pause(tree: Any) -> AsyncIterator[Any]:
    """Another process of arbora on the same engine; the first one died in the pause."""
    link = Link(tree.engine)
    tree.authority._engine_provider = lambda: link
    async with paused_while_two_work(tree) as running:
        await _waits(running)
        link.dead = True
        running.cancel()
        await asyncio.wait({running})
    _holds_pass(tree)
    tree.told.answers.clear()
    yield with_pauses(host_of(tree.engine, tree.told))


async def _swept(tree: Any) -> list[str]:
    """What the watch over the ended holds does with each run, in one round."""
    from arbora.a2a.run_reclaim import A2ARunReclaimConsumer, ExpiredLeaseCandidates

    consumer = A2ARunReclaimConsumer(
        authority=tree.authority,
        candidates=ExpiredLeaseCandidates(
            tree.authority.work_engine, lambda: (WHO,), clock=time.time
        ),
        clock=time.time,
        work_engine_provider=tree.authority.work_engine,
    )
    return [one.outcome for one in await consumer.run_once()]


def _goes_on(tree: Any) -> None:

    with use_session(WHO):
        tree.authority.goes_on(first_item(tree), WHO)


def _status(tree: Any) -> str:
    return str(tree.engine.work_items.rows[first_item(tree)]["status"])


@pytest.mark.spec("ARBORA-CAPACITY-R756.2")
async def test_a_restart_keeps_the_pause_and_each_agent_runs_once(tree: Any) -> None:
    async with restarted_in_the_pause(tree) as after:
        assert await _swept(after) == ["left"]
        assert _status(after) == "leased" and len(tree.told.asked) == 2
        pause(after, paused=False)
        _goes_on(after)
        await until(lambda: _status(after) == "succeeded")
    asked = sorted(name for name, _text in tree.told.asked)
    assert asked == ["alerts/b", "arbora", "hosts/a", "hosts/c"]
    assert {row["status"] for row in children(after).values()} == {"succeeded"}
    assert "found by hosts/a" in tree.told.of("hosts/c")


@pytest.mark.spec("ARBORA-CAPACITY-R756.2")
async def test_a_stop_after_the_restart_ends_the_paused_tree(tree: Any) -> None:
    async with restarted_in_the_pause(tree) as after:
        item = first_item(after)
        with use_session(WHO):
            assert work_items.note_stop(after.engine, item, item_id=item)
        assert await _swept(after) == ["interrupted"]
    assert _status(after) == "cancelled" and len(tree.told.asked) == 2


@pytest.mark.spec("ARBORA-CAPACITY-R756.2")
async def test_a_run_that_was_not_paused_ends_with_the_restart(tree: Any) -> None:
    async with restarted_in_the_pause(tree) as after:
        row = after.engine.work_items.rows[first_item(after)]
        row["metadata"].pop(work_items.PAUSE_KEY)
        assert await _swept(after) == ["interrupted"]
    assert _status(after) == "failed" and len(tree.told.asked) == 2


@pytest.mark.spec("ARBORA-CAPACITY-R756.2")
@pytest.mark.parametrize("hold_s", [30.0, 300.0])
@pytest.mark.parametrize("renewed_ms", [0, 1])
async def test_a_run_that_was_renewed_after_its_pause_was_not_left_in_it(
    tree: Any, renewed_ms: int, hold_s: float
) -> None:
    """Another hold than before the restart lets no run that worked begin anew."""
    async with restarted_in_the_pause(tree) as after:
        pause(after, paused=False)
        row = after.engine.work_items.rows[first_item(after)]
        row["lease_expires_at_ms"] += renewed_ms
        after.authority.runs.hold_s = hold_s
        assert await _swept(after) == [["left"], ["interrupted"]][renewed_ms]


@pytest.mark.spec("ARBORA-CAPACITY-R756.2")
def test_the_last_of_two_pauses_says_until_when_a_run_was_held(
    store: DurableStore,
) -> None:
    [row] = [row for row in store.rows[TENANT] if row["work_item_id"] == "first"]
    for until in (1_000, 2_000):
        _set(store, "first", True)
        row["lease_expires_at_ms"] = until
        _set(store, "first", False)
        assert work_items.held_at_resume(row) == until


@pytest.mark.spec("ARBORA-CAPACITY-R756.2")
@pytest.mark.parametrize("sent", [True, False])
async def test_an_agent_cut_off_in_its_work_is_begun_anew_only_without_a_sent_call(
    tree: Any, sent: bool
) -> None:
    async with restarted_in_the_pause(tree) as after:
        hosts = children(after)["hosts"]
        hosts["status"] = "running"
        if sent:
            call = {"tool": "remove", "answers": "approval-1", "outcome": "ok"}
            run = hosts["work_item_id"].rpartition(":")[2]
            after.engine.calls[run] = [{"payload": json.dumps(call), "at_ms": 1}]
        assert await _swept(after) == ["left", "left"]
        pause(after, paused=False)
        _goes_on(after)
        await until(lambda: _status(after) not in ("leased", "running"))
    asked = [name for name, _text in tree.told.asked]
    assert asked.count("hosts/a") == (1 if sent else 2)
    assert children(after)["hosts"]["status"] == ("failed" if sent else "succeeded")


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> DurableStore:
    who = SimpleNamespace(tenant=TENANT, owner="alice")
    monkeypatch.setattr(work_items, "_session", lambda: who)
    parent = {"run_id": "run-first", "task_id": "s"}
    rows = [_item("first", "alice", "running")]
    for name in ("left", "right"):
        rows.append(_item(name, "alice", "running", **{PARENT_KEY: parent}))
    below = {"run_id": "run-left", "task_id": "s"}
    rows.append(_item("deep", "alice", "running", **{PARENT_KEY: below}))
    return DurableStore(rows)


def _set(store: DurableStore, item_id: str, paused: bool) -> None:
    engine = SimpleNamespace(work_items=store)
    assert work_items.write_pause(engine, "first", paused=paused, item_id=item_id)


def _held(store: DurableStore, *line: str, **how: Any) -> asyncio.Task[None]:
    engine = SimpleNamespace(work_items=store)
    pauses = RunPauses(lambda: engine, poll_s=0.01, **how)
    run, *above = [_run(name) for name in line]
    return asyncio.create_task(pauses.hold(run, above))


async def test_a_pause_of_a_child_holds_its_branch_and_stays_after_the_tree(
    store: DurableStore,
) -> None:
    _set(store, "left", True)
    await asyncio.wait_for(_held(store, "right", "first"), 1)
    await asyncio.wait_for(_held(store, "first"), 1)
    left = _held(store, "left", "first")
    deep = _held(store, "deep", "left", "first")
    _set(store, "first", True)
    right = _held(store, "right", "first")
    assert await _waits(left) and await _waits(deep) and await _waits(right)
    _set(store, "first", False)
    await asyncio.wait_for(right, 1)
    assert await _waits(left) and await _waits(deep)
    _set(store, "left", False)
    await asyncio.wait_for(asyncio.gather(left, deep), 1)


async def test_the_pause_costs_one_read_at_any_depth(store: DurableStore) -> None:
    read: list[str] = []
    get = store.get

    def noted(*, tenant: str, work_item_id: str) -> Any:
        read.append(work_item_id)
        return get(tenant=tenant, work_item_id=work_item_id)

    store.get = noted  # type: ignore[method-assign]
    await _held(store, "deep", "left", "first")
    assert read == ["first"]


async def test_a_pause_above_counts_for_the_time_of_the_pause(
    store: DurableStore,
) -> None:
    _set(store, "first", True)
    with pytest.raises(PausedTooLong):
        await asyncio.wait_for(_held(store, "deep", "left", "first", max_s=0.05), 2)


async def test_a_pause_has_no_end_of_its_own_and_reminds_its_person_once(
    store: DurableStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _set(store, "first", True)
    later = time.time() + 40 * 86_400
    monkeypatch.setattr("arbora.run_pauses.time.time", lambda: later)
    said: list[tuple[str, str]] = []
    config = RuntimeConfig()
    host = SimpleNamespace(tell=lambda *told: said.append(told))
    assert config.run_pause_max_s is None and config.run_pause_notice_s == 86_400
    config.agent_dispatch_claim_ttl_s = 45.0
    pauses = RunPauses.of(lambda: SimpleNamespace(work_items=store), config, host)
    assert pauses.hold_s == 45.0
    pauses._poll_s, pauses.stops = 0.01, None
    run, *above = [_run(name) for name in ("deep", "left", "first")]
    held = asyncio.create_task(pauses.hold(run, above))
    assert await _waits(held)
    [(person, text)] = said
    assert person == str(run.session.actor.actor_id)
    assert text.startswith("Your run run-first is paused since 960 hours.")
    _set(store, "first", False)
    await asyncio.wait_for(held, 1)


@pytest.mark.spec("ARBORA-CAPACITY-R756.3")
def test_the_pause_is_shown_per_step_and_for_the_tree(store: DurableStore) -> None:
    def shown() -> dict[str, tuple[str, list[str], str]]:
        agents = project(list(store.rows[TENANT]), [], tenant=TENANT)
        return {
            one.run_id.removeprefix("run-"): (
                one.state,
                one.paused_by,
                one.controls[0],
            )
            for one in agents
        }

    _set(store, "left", True)
    assert shown() == {
        "first": ("running", [], "pause"),
        "left": ("paused", ["run-left"], "resume"),
        "right": ("running", [], "pause"),
        "deep": ("paused", ["run-left"], "pause"),
    }
    _set(store, "first", True)
    assert shown()["right"] == ("paused", ["run-first"], "pause")
    assert shown()["left"] == ("paused", ["run-left", "run-first"], "resume")


@pytest.mark.spec("ARBORA-CAPACITY-R756.3")
async def test_a_pause_and_its_end_are_told_once_on_the_record(
    store: DurableStore,
) -> None:
    told: list[dict[str, Any]] = []
    _set(store, "first", True)
    held = _held(store, "left", "first", emit=told.append)
    assert await _waits(held)
    _set(store, "first", False)
    await asyncio.wait_for(held, 1)
    assert [(one["type"], one["run_id"]) for one in told] == [
        ("run_paused", "run-left"),
        ("run_resumed", "run-left"),
    ]
    assert told[0]["paused_by"] == ["first"]
