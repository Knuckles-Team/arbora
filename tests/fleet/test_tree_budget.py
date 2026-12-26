"""One budget for a whole tree of agents (ARBORA-A2A-R043.4).

The model is scripted and the engine is a stand-in here: these tests prove what is counted,
who still starts and how the work goes on. ``tests/fleet/test_tree_budget_real_engine.py``
proves the account on the real engine, with two processes, a restart and the rights.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import time
from collections.abc import AsyncIterator
from dataclasses import replace
from types import SimpleNamespace
from typing import Any, cast

import pytest
from medulla.client import EngineResponseError
from pydantic_ai.models.function import FunctionModel

from arbora.a2a.agent_start import BUDGET_KEY
from arbora.a2a.event_log import A2AEventLog
from arbora.a2a.run_budget import budget_part, raise_budget
from arbora.agent_runs import step_gate
from arbora.api.domain.agent_host.agent_refusal import AgentStartRefused
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops.agents import BudgetShown, task_record
from arbora.core.run_end import RunEnd, RunEnded
from arbora.core.settings import RuntimeConfig
from arbora.core.tool_work import timed_tool, waited_time
from arbora.core.tree_budget import (
    Account,
    Amount,
    Holder,
    ModelPrice,
    Reservation,
    TreeBudget,
)
from arbora.fleet.gated_model import ModelDoor, current_run
from arbora.fleet.model_slots import ModelObservations, ModelSlots
from arbora.run_pauses import RunPauses
from arbora.security.session import use_session
from arbora.tree_budgets import TreeBudgets
from tests.a2a.test_agent_steps import LEAD, _message, children, graph, served
from tests.fleet.test_many_parts import PARTS, PLACES, _Limit, _parts
from tests.fleet.test_tree_pause import first_item, until
from tests.test_agents_run_end_to_end import FakeEngine, session

__all__ = ["served"]

pytestmark = [
    pytest.mark.real_agent_check,
    pytest.mark.spec("ARBORA-A2A-R043.4"),
]

WHO = session(frozenset({"kg:read", "kg:write"}))
_KEYS = itertools.count()
HOLDER = Holder("item:one", 1)


@pytest.fixture
def host(served: Any) -> Any:
    """The served graph behind the real door, with four places at the model."""
    served.price = None
    slots = ModelSlots(
        cast(Any, _Limit()), ModelObservations(), entry_of=lambda _name: {}, processes=1
    )
    pauses = RunPauses(served.authority.work_engine, poll_s=0.01)
    served.authority.runs._pauses = pauses
    served.authority.events = A2AEventLog(lambda: served.engine, config=RuntimeConfig())
    door = ModelDoor(slots, pauses, current_run, served.authority.budgets)

    async def streamed(messages: Any, info: Any) -> AsyncIterator[str]:
        yield (await served.told(messages, info)).parts[0].content

    model = FunctionModel(served.told, stream_function=streamed)
    ports = served.authority._ports
    ports.bind(
        replace(
            ports.ports,
            models=lambda name: door(name, model, served.price),
            step_gate=step_gate,
        )
    )
    return served


async def _start(host: Any, made: Any, budget: TreeBudget | None) -> Any:
    with use_session(WHO):
        pinned = await host.authority.agents.pinned(made, WHO)
        return await asyncio.wait_for(
            host.authority.dispatch(
                message=_message(),
                idempotency_key=f"k-{next(_KEYS)}",
                decision=LEAD,
                graph=pinned,
                budget=budget,
            ),
            60,
        )


async def _read(host: Any, task_id: str) -> dict[str, Any]:
    with use_session(WHO):
        return task_record(await host.authority.get(task_id))


async def _raise(host: Any, run_id: str, key: str = "more", **limits: Any) -> Any:
    with use_session(WHO):
        return await raise_budget(host.authority, run_id, TreeBudget(**limits), key)


def _states(host: Any) -> list[str]:
    return [row["status"] for row in children(host).values()]


async def _one_part_costs(host: Any) -> int:
    """The tokens of one part of the big graph, measured with a budget that is enough."""
    with use_session(WHO):
        await _start(host, graph(), TreeBudget(tokens=10**9))
        [root] = {key for space, key in host.engine.kv if space == "agents.budget"}
        account = await host.authority.budgets.read(root)
    host.engine.work_items.rows.clear()
    host.told.asked.clear()
    return account.spent.tokens // 4


async def test_eighty_parts_end_at_the_budget_and_go_on_when_a_person_raises_it(
    host: Any,
) -> None:
    limit = 20 * await _one_part_costs(host)
    task = await _start(host, _parts(), TreeBudget(tokens=limit))
    record = await _read(host, task.id)
    assert (record["state"], record["error_code"]) == ("failed", "BUDGET_USED_UP")
    assert record["budget"]["limit"]["tokens"] == limit and record["budget"]["used_up"]
    assert record["budget"]["spent"]["tokens"] <= limit
    done, asked = _states(host).count("succeeded"), len(host.told.asked)
    assert 0 < done < PARTS and asked == done
    # The run that leads the parts asked no model, so nothing claims to be an answer.
    assert "arbora" not in {name for name, _text in host.told.asked}

    # Raised, the work goes on: each finished part keeps its result, and none is done twice.
    raised = await _raise(host, task.id, tokens=10**9)
    assert raised["run_id"] != task.id
    assert raised["budget"]["spent"]["tokens"] >= record["budget"]["spent"]["tokens"]
    again = host.authority._work_item_id(raised["run_id"])
    rows = host.engine.work_items.rows
    async with asyncio.timeout(60):
        while rows[again]["status"] not in {"succeeded", "failed"}:
            await asyncio.sleep(0.05)
    assert rows[again]["status"] == "succeeded"
    record = await _read(host, raised["run_id"])
    assert record["goes_on_from"] == task.id
    names = [name for name, _text in host.told.asked]
    assert len(names) == len({*names}) == PARTS + 1
    assert all(f"found by a/part-{n}" in host.told.of("arbora") for n in range(PARTS))
    # The same call again names the same run and starts nothing.
    assert (await _raise(host, task.id, tokens=10**9))["run_id"] == raised["run_id"]
    assert len(host.told.asked) == PARTS + 1


async def test_a_tree_that_works_gets_a_higher_budget(host: Any) -> None:
    hold = asyncio.Event()

    async def waits() -> str:
        await hold.wait()
        return "found"

    host.told.answers["hosts/a"] = waits
    running = asyncio.create_task(_start(host, graph(), TreeBudget(tokens=10**6)))
    await until(lambda: len(host.told.asked) == 2)
    run_id = first_item(host).rpartition(":")[2]
    raised = await _raise(host, run_id, tokens=2 * 10**6)
    assert raised["run_id"] == run_id
    assert raised["budget"]["limit"] == {"tokens": 2 * 10**6}
    with pytest.raises(OperationRefused) as lower:
        await _raise(host, run_id, tokens=10)
    assert lower.value.details["reason"] == "tokens is not higher than the budget now"
    child = children(host)["hosts"]["work_item_id"].rpartition(":")[2]
    with pytest.raises(OperationRefused) as inner:
        await _raise(host, child, tokens=3 * 10**6)
    assert "first run" in inner.value.details["reason"]
    hold.set()
    assert (await running).status.state.value == "completed"
    assert {row["metadata"][BUDGET_KEY]["tokens"] for row in children(host).values()}


@pytest.mark.parametrize("record", [None, b"{}", b'{"budget": {"tokens": 5}}'])
async def test_a_tree_whose_account_is_gone_or_broken_starts_no_request(
    host: Any, record: bytes | None
) -> None:
    kept = host.authority.budgets.open

    async def then_lost(run_id: str, *more: Any) -> None:
        await kept(run_id, *more)
        slot = ("agents.budget", run_id)
        if record is None:
            del host.engine.kv[slot]
        else:
            host.engine.kv[slot] = (record, 2)

    host.authority.budgets.open = then_lost
    task = await _start(host, graph(), TreeBudget(tokens=10**6))
    shown = await _read(host, task.id)
    assert (shown["state"], shown["error_code"]) == ("failed", "BUDGET_NOT_KNOWN")
    assert host.told.asked == []
    assert shown["budget"]["text"] == "what was used could not be read"


async def test_without_a_budget_the_record_says_that_there_is_no_limit(
    host: Any,
) -> None:
    task = await _start(host, graph(), None)
    assert (await _read(host, task.id))["budget"]["text"] == "no limit set"
    assert not [space for space, _key in host.engine.kv if space == "agents.budget"]
    with pytest.raises(OperationRefused) as none:
        await _raise(host, task.id, tokens=5)
    assert "no budget" in none.value.details["reason"]


async def test_the_operator_gives_a_budget_to_each_start_that_names_none(
    host: Any,
) -> None:
    host.authority.budget = TreeBudget(seconds=500)
    task = await _start(host, graph(), None)
    shown = (await _read(host, task.id))["budget"]
    assert shown["limit"] == {"tokens": None, "cost": None, "seconds": 500.0}
    assert 0.15 < shown["spent"]["seconds"] < 30


async def test_a_cost_without_a_price_is_not_known_and_not_zero(host: Any) -> None:
    task = await _start(host, graph(), TreeBudget(cost=5.0))
    record = await _read(host, task.id)
    assert record["error_code"] == "PRICE_NOT_KNOWN" and host.told.asked == []

    host.engine.work_items.rows.clear()
    host.engine.kv.clear()
    host.price = ModelPrice(input_per_million=1000.0, output_per_million=2000.0)
    task = await _start(host, graph(), TreeBudget(cost=5.0))
    record = await _read(host, task.id)
    assert record["state"] == "done"
    assert 0 < record["budget"]["spent"]["cost"] < 5
    assert record["budget"]["spent"]["requests_without_price"] == 0


async def test_only_a_person_names_or_raises_a_budget(
    host: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    scope = SimpleNamespace(
        ownership=SimpleNamespace(
            definition=SimpleNamespace(budget={"tokens": 7}), root_run="run"
        ),
        outer=None,
        active=True,
    )
    from arbora import agent_runs

    token = agent_runs.NATIVE_RUN.set(cast(Any, scope))
    try:
        assert await budget_part(host.authority, "child", None) == {
            BUDGET_KEY: {"tokens": 7}
        }
        with pytest.raises(AgentStartRefused) as named:
            await budget_part(host.authority, "child", TreeBudget(tokens=9))
        assert named.value.reason == "budget_only_by_a_person"
    finally:
        agent_runs.NATIVE_RUN.reset(token)
    agent = replace(WHO.actor, delegated=True)
    with (
        use_session(WHO.with_actor(agent)),
        pytest.raises(AgentStartRefused) as refused,
    ):
        await raise_budget(host.authority, "run", TreeBudget(tokens=9), "k")
    assert refused.value.reason == "agent_start_needs_a_person"


class _Unsteady(FakeEngine):
    """Some writes are done and get no answer, and some lose to another process."""

    def __init__(self) -> None:
        super().__init__()
        self.sent = 0

    async def _send(self, method: str, params: Any, *more: Any, **told: Any) -> Any:
        if method == "KvCas" and params["expected_version"]:
            self.sent += 1
            if self.sent % 3 == 1:
                await super()._send(method, params, *more, **told)
                raise ConnectionResetError("no answer")
            if self.sent % 3 == 2:
                raise EngineResponseError("WRITE_CONFLICT")
        return await super()._send(method, params, *more, **told)


async def _no_wait(_seconds: float) -> None:
    await asyncio.sleep(0)


def _new(name: str, tokens: int, holder: Holder = HOLDER) -> Reservation:
    return Reservation(name, holder, Amount(tokens=tokens))


async def test_a_repeated_reservation_or_use_counts_once() -> None:
    engine = _Unsteady()
    budgets = TreeBudgets(lambda: engine, pause=_no_wait)
    await budgets.open("tree", TreeBudget(tokens=1000))
    for number in range(20):
        await budgets.reserve("tree", _new(f"r{number}", 40))
        await budgets.settle("tree", f"r{number}", Amount(tokens=30), 10)
        await budgets.settle("tree", f"r{number}", Amount(tokens=30), 10)
    account = await budgets.read("tree")
    assert (account.spent.tokens, dict(account.open)) == (600, {})
    assert account.longest_output == 10
    assert (await budgets.raise_to("tree", TreeBudget(tokens=2000))).budget.tokens
    assert not budgets._later


async def test_a_write_that_never_succeeds_ends_by_name_and_sends_nothing() -> None:
    engine = FakeEngine()
    budgets = TreeBudgets(lambda: engine, pause=_no_wait)
    await budgets.open("tree", TreeBudget(tokens=1000))

    async def broken(*_asked: Any, **_told: Any) -> Any:
        raise ConnectionResetError("no answer")

    engine._send = broken  # type: ignore[method-assign]
    with pytest.raises(RunEnded) as ended:
        await budgets.reserve("tree", _new("r", 40))
    assert ended.value.reason is RunEnd.BUDGET_NOT_KNOWN


async def test_a_use_that_could_not_be_written_is_written_with_the_next_one() -> None:
    engine = FakeEngine()
    budgets = TreeBudgets(lambda: engine, pause=_no_wait)
    await budgets.open("tree", TreeBudget(tokens=1000))
    await budgets.reserve("tree", _new("one", 700))
    works = engine._send

    async def broken(*_asked: Any, **_told: Any) -> Any:
        raise ConnectionResetError("no answer")

    engine._send = broken  # type: ignore[method-assign]
    await budgets.settle("tree", "one", Amount(tokens=100))
    engine._send = works  # type: ignore[method-assign]
    # Without the use of the first one there would be no room for this one.
    await budgets.reserve("tree", _new("two", 700))
    account = await budgets.read("tree")
    assert account.spent.tokens == 100 and set(account.open) == {"two"}


@pytest.mark.parametrize(
    ("row", "dies"),
    [
        (None, True),
        ({"status": "failed", "lease": 60}, True),
        ({"status": "leased", "lease": -1}, True),
        ({"status": "leased", "lease": 60}, False),
    ],
)
async def test_a_dead_reservation_counts_in_full_and_a_live_one_is_waited_for(
    row: dict[str, Any] | None, dies: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = FakeEngine()
    looked: list[float] = []

    async def pause(seconds: float) -> None:
        looked.append(seconds)
        await asyncio.sleep(0)
        if len(looked) == 5:
            await budgets.settle("tree", "old", Amount(tokens=100))

    budgets = TreeBudgets(lambda: engine, pause=pause)
    until_ms = int((time.time() + (row or {}).get("lease", 0)) * 1000)
    held = None if row is None else {**row, "lease_expires_at_ms": until_ms}
    monkeypatch.setattr(budgets, "_item", lambda _item_id: held)
    await budgets.open("tree", TreeBudget(tokens=1000))
    await budgets.reserve("tree", _new("old", 800))
    new = budgets.reserve("tree", _new("new", 300, Holder("item:two", 1)))
    if dies:
        with pytest.raises(RunEnded) as ended:
            await new
        assert ended.value.reason is RunEnd.BUDGET_USED_UP and not looked
        assert (await budgets.read("tree")).spent.tokens == 800
    else:
        await new
        assert (await budgets.read("tree")).spent.tokens == 100 and len(looked) == 5


async def test_a_run_that_begins_again_counts_what_its_dead_process_had_open() -> None:
    engine = FakeEngine()
    budgets = TreeBudgets(lambda: engine, pause=_no_wait)
    await budgets.open("tree", TreeBudget(tokens=1000))
    await budgets.reserve("tree", _new("old", 300))
    await budgets.reserve("tree", _new("other", 100, Holder("item:two", 1)))
    await budgets.reserve("tree", _new("new", 200, Holder(HOLDER.item_id, 2)))
    account = await budgets.read("tree")
    assert account.spent.tokens == 300 and set(account.open) == {"other", "new"}


def test_an_account_reads_back_as_it_was_written() -> None:
    account = Account(TreeBudget(tokens=9, cost=0.5)).reserved(_new("r", 4))
    kept = json.loads(json.dumps(account.record()))
    assert Account.of_record(kept) == account
    assert account.settled("other", Amount(tokens=3)) is account
    with pytest.raises(ValueError, match="not readable"):
        Account.of_record({**kept, "spent": {"apples": 1}})
    with pytest.raises(ValueError, match="names tokens, cost or seconds"):
        TreeBudget()


def test_a_tool_that_waits_spends_no_time() -> None:
    with timed_tool() as time_of:
        time.sleep(0.05)
        with waited_time():
            time.sleep(0.2)
    assert 0.04 < time_of.worked < 0.15


def test_the_operator_s_budget_is_checked_at_the_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ARBORA_TREE_BUDGET", '{"token": 5}')
    with pytest.raises(ValueError, match="token"):
        assert RuntimeConfig().tree_budget
    monkeypatch.setenv("ARBORA_TREE_BUDGET", '{"tokens": 5}')
    assert RuntimeConfig().tree_budget == {"tokens": 5}
    assert BudgetShown.model_validate({"text": "no limit set"}).limit is None
    assert PLACES < PARTS
