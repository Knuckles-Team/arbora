"""Who gets the places of a model, and how long one waits (ARBORA-CAPACITY-R752.1 to .4)."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.fleet.throttle_service import CapacityThrottled, ModelCapacity
from arbora.fleet.model_slots import ModelObservations, ModelSlots, NoPlaceAtModel
from arbora.mcp_server.process_send import require_own


class _Limit:
    """The engine's answer, which a test changes."""

    def __init__(self, places: int, breaker: str = "closed") -> None:
        self.places, self.breaker = places, breaker

    async def limit_for(self, _endpoint: str) -> ModelCapacity:
        return ModelCapacity(self.places, self.breaker, self.places)


def _slots(
    places: int,
    capacity: Mapping[str, Any] | None = None,
    processes: int = 1,
    limit: _Limit | None = None,
) -> ModelSlots:
    entry = {"capacity": capacity} if capacity else {}
    gate: Any = limit or _Limit(places)
    return ModelSlots(
        gate, ModelObservations(), entry_of=lambda _name: entry, processes=processes
    )


class _Requests:
    """Requests that stay under way until the test lets them go."""

    def __init__(self, slots: ModelSlots) -> None:
        self.slots = slots
        self.order: list[str] = []
        self._ends: dict[str, asyncio.Event] = {}
        self.tasks: dict[str, asyncio.Task[None]] = {}

    async def _one(self, name: str, run: str | None, endpoint: str) -> None:
        async with self.slots.slot(endpoint, run):
            self.order.append(name)
            await self._ends[name].wait()

    async def ask(self, name: str, run: str | None, endpoint: str = "m") -> None:
        self._ends[name] = asyncio.Event()
        self.tasks[name] = asyncio.create_task(self._one(name, run, endpoint))
        await _settle()

    async def end(self, name: str) -> None:
        self._ends[name].set()
        await self.tasks[name]
        await _settle()

    async def close(self) -> None:
        for task in self.tasks.values():
            task.cancel()
        await asyncio.gather(*self.tasks.values(), return_exceptions=True)


async def _settle() -> None:
    for _ in range(10):
        await asyncio.sleep(0)


@pytest.mark.spec("ARBORA-CAPACITY-R752.1")
async def test_the_seventeenth_and_eighteenth_wait_and_then_run() -> None:
    requests = _Requests(_slots(16))
    for number in range(18):
        await requests.ask(f"q{number}", f"run{number}")
    assert len(requests.order) == 16
    assert requests.slots.load("m") == {"in_use": 16, "waiting": 2}
    await requests.end("q0")
    await requests.end("q1")
    assert requests.order[16:] == ["q16", "q17"]
    await requests.close()
    assert requests.slots.load("m") == {"in_use": 0, "waiting": 0}


@pytest.mark.spec("ARBORA-CAPACITY-R752.1")
async def test_a_run_with_many_requests_does_not_keep_out_another_run() -> None:
    requests = _Requests(_slots(2))
    for name in ("a1", "a2", "a3", "a4"):
        await requests.ask(name, "many")
    await requests.ask("b1", "one")
    await requests.end("a1")
    # "many" still has a request under way, and "one" has none.
    assert requests.order == ["a1", "a2", "b1"]
    await requests.end("a2")
    assert requests.order[-1] == "a3"
    await requests.close()


@pytest.mark.spec("ARBORA-CAPACITY-R752.1")
async def test_a_lead_with_many_sub_agents_counts_as_one() -> None:
    slots, order = _slots(2), []
    asked = [("lead", "lead"), ("sub-1", "lead"), ("sub-2", "lead"), ("other", "other")]
    ends = {run: asyncio.Event() for run, _root in asked}

    async def ask(run: str, root: str) -> None:
        async with slots.slot("m", run, root):
            order.append(run)
            await ends[run].wait()

    tasks = [asyncio.create_task(ask(*pair)) for pair in asked]
    await _settle()
    assert order == ["lead", "sub-1"]
    assert (slots.line_of("sub-2") or {})["position"] == 2
    ends["lead"].set()
    await _settle()
    assert order[-1] == "other"
    for end in ends.values():
        end.set()
    await asyncio.gather(*tasks)


@pytest.mark.spec("ARBORA-CAPACITY-R752.1")
async def test_a_swarm_of_fifty_does_not_hold_up_one_question() -> None:
    slots, order, ends = _slots(14), [], []

    async def ask(run: str, root: str) -> None:
        end = asyncio.Event()
        async with slots.slot("m", run, root):
            order.append(run)
            ends.append(end)
            await end.wait()

    swarm = [asyncio.create_task(ask(f"agent-{n}", "swarm")) for n in range(50)]
    await _settle()
    question = asyncio.create_task(ask("question", "question"))
    await _settle()
    assert len(order) == 14
    ends[0].set()
    await _settle()
    assert order[14:] == ["question"]
    for task in (*swarm, question):
        task.cancel()
    await asyncio.gather(*swarm, question, return_exceptions=True)


@pytest.mark.spec("ARBORA-CAPACITY-R752.1")
async def test_a_place_goes_to_the_one_who_waits_and_not_to_a_newcomer() -> None:
    requests = _Requests(_slots(1))
    await requests.ask("first", "a")
    await requests.ask("waits", "b")
    requests._ends["first"].set()
    await requests.tasks["first"]
    await requests.ask("newcomer", "c")
    assert requests.order == ["first", "waits"]
    await requests.close()


@pytest.mark.spec("ARBORA-CAPACITY-R752.1")
async def test_a_stopped_run_gives_its_turn_and_its_place_back() -> None:
    requests = _Requests(_slots(1))
    for name in ("holds", "stopped", "next"):
        await requests.ask(name, name)
    requests.tasks["stopped"].cancel()
    await _settle()
    assert requests.slots.load("m") == {"in_use": 1, "waiting": 1}
    requests.tasks["holds"].cancel()
    await _settle()
    assert requests.order == ["holds", "next"]
    await requests.close()


@pytest.mark.spec("ARBORA-CAPACITY-R752.1")
async def test_a_request_that_is_stopped_as_it_gets_its_place_loses_no_place() -> None:
    requests = _Requests(_slots(1))
    await requests.ask("holds", "a")
    await requests.ask("waits", "b")
    requests._ends["holds"].set()
    await requests.tasks["holds"]
    requests.tasks["waits"].cancel()
    await _settle()
    assert requests.slots.load("m") == {"in_use": 0, "waiting": 0}
    await requests.close()


@pytest.mark.spec("ARBORA-CAPACITY-R752.1")
async def test_a_lower_limit_holds_for_those_who_waited_already() -> None:
    limit = _Limit(2)
    requests = _Requests(_slots(2, limit=limit))
    for name in ("a", "b", "c"):
        await requests.ask(name, name)
    limit.places = 1
    await requests.end("a")
    assert requests.order == ["a", "b"]
    await requests.end("b")
    assert requests.order == ["a", "b", "c"]
    await requests.close()


@pytest.mark.spec("ARBORA-CAPACITY-R752.1")
async def test_a_breaker_that_opens_refuses_those_who_wait() -> None:
    limit = _Limit(1)
    requests = _Requests(_slots(1, limit=limit))
    await requests.ask("holds", "a")
    await requests.ask("waits", "b")
    limit.places, limit.breaker = 0, "open"
    await requests.end("holds")
    with pytest.raises(CapacityThrottled):
        await requests.tasks["waits"]
    assert requests.slots.load("m") == {"in_use": 0, "waiting": 0}


@pytest.mark.spec("ARBORA-CAPACITY-R752.1")
async def test_two_models_of_one_group_share_its_places() -> None:
    requests = _Requests(_slots(2, {"group": "gpu", "group_slots": 2}))
    await requests.ask("a", "a", "one")
    await requests.ask("b", "b", "other")
    await requests.ask("c", "c", "one")
    assert requests.order == ["a", "b"]
    await requests.end("b")
    assert requests.order == ["a", "b", "c"]
    await requests.close()


@pytest.mark.spec("ARBORA-CAPACITY-R752.3")
async def test_each_process_takes_its_part_of_the_places() -> None:
    requests = _Requests(_slots(16, processes=3))
    for number in range(7):
        await requests.ask(f"q{number}", f"run{number}")
    assert requests.slots.load("m") == {"in_use": 5, "waiting": 2}
    assert _slots(1, processes=3).part_of(1) == 1
    await requests.close()


@pytest.mark.spec("ARBORA-CAPACITY-R752.4")
async def test_nobody_waits_for_ever_and_the_answer_has_a_name() -> None:
    slots = _slots(1, {"wait_seconds": 0.05})
    requests = _Requests(slots)
    await requests.ask("holds", "a")
    with pytest.raises(NoPlaceAtModel, match="no place at the model") as refused:
        async with slots.slot("m", "b"):
            raise AssertionError("there is no place")
    assert refused.value.reason == "NO_PLACE_AT_MODEL"
    assert slots.load("m") == {"in_use": 1, "waiting": 0}
    await requests.close()


@pytest.mark.spec("ARBORA-CAPACITY-R752.4")
async def test_a_time_limit_of_the_work_itself_is_no_wait_for_a_place() -> None:
    slots = _slots(1, {"wait_seconds": 0.05})
    with pytest.raises(TimeoutError):
        async with slots.slot("m"):
            await asyncio.sleep(0.1)  # longer than one may wait, and it has its place
            raise TimeoutError("the model hangs")


@pytest.mark.spec("ARBORA-CAPACITY-R752.4")
async def test_a_run_that_waits_shows_its_place_in_the_line() -> None:
    from arbora.fleet.running_agents import _with_wait, project

    requests = _Requests(_slots(1))
    for name in ("holds", "next", "last"):
        await requests.ask(name, f"run-{name}")
    items: list[Mapping[str, Any]] = [
        {
            "work_item_id": f"work-item:{name}",
            "status": "running",
            "metadata": {"a2a_run_id": f"run-{name}"},
        }
        for name in ("holds", "next", "last")
    ]
    agents = [
        _with_wait(agent, requests.slots) for agent in project(items, [], tenant="t")
    ]
    holds, following, last = (agent.waits_for_model for agent in agents)
    assert holds is None and following is not None and last is not None
    assert (following.endpoint, following.position, last.position) == ("m", 1, 2)
    await requests.close()


@pytest.mark.spec("ARBORA-CAPACITY-R752.2")
async def test_a_run_and_its_sub_agents_count_as_one_run() -> None:
    from pydantic_ai.models.test import TestModel

    from arbora.fleet.gated_model import ModelDoor

    asked: list[Any] = []

    class _Slots(ModelSlots):
        def slot(self, endpoint: str, run: Any = None, root: Any = None) -> Any:
            asked.append((endpoint, run, root))
            return super().slot(endpoint, run, root)

    gate: Any = _Limit(4)
    run = SimpleNamespace(run_id="r2", root_run="r1")
    door = ModelDoor(_Slots(gate, ModelObservations()), run_of=lambda: run)
    async with door("m", TestModel()).place(), door("m", TestModel()).place():
        assert asked == [("m", "r2", "r1")] * 2


def _timed(capacity: Mapping[str, Any]) -> tuple[_Requests, ModelObservations]:
    """Requests that each take nine seconds."""
    now = iter(range(0, 100_000, 9_000))
    kept = ModelObservations(lambda: next(now))
    gate: Any = _Limit(1)
    entry = {"capacity": capacity}
    slots = ModelSlots(gate, kept, entry_of=lambda _name: entry)
    return _Requests(slots), kept


@pytest.mark.spec("ARBORA-CAPACITY-R752.9")
@pytest.mark.parametrize(("named", "told"), [(None, 0), (60, 0), (5, 9_000)])
async def test_only_an_answer_that_is_slow_for_its_model_is_told_as_slow(
    named: float | None, told: int
) -> None:
    requests, kept = _timed({"slow_after_seconds": named})
    await requests.ask("answered", "a")
    await requests.end("answered")
    [answer] = kept.recorded("m")
    assert (answer["latency_ms"], answer["outcome"]) == (told, "success")


@pytest.mark.spec("ARBORA-CAPACITY-R752.9")
async def test_a_run_that_a_person_stops_is_no_failure_of_the_model() -> None:
    requests, kept = _timed({})
    await requests.ask("stopped", "a")
    requests.tasks["stopped"].cancel()
    await _settle()
    assert kept.recorded("m") == []


# --- several processes ---


class _Store:
    """The key-value part of an engine, for the signs of life."""

    def __init__(self) -> None:
        self.rows: dict[str, bytes] = {}

    async def send(self, method: str, params: dict[str, Any], tenant: str) -> Any:
        require_own(method, params)
        assert (params["namespace"], tenant) == ("model.process", "t1")
        if method == "KvPut":
            self.rows[params["key"]] = params["value"]
        elif method == "KvDelete":
            del self.rows[params["key"]]
        else:
            rows = [{"key": k, "value": list(v)} for k, v in self.rows.items()]
            return {"entries": rows}
        return {}


@pytest.mark.spec("ARBORA-CAPACITY-R752.3")
async def test_the_health_report_names_another_number_of_live_processes() -> None:
    from arbora.fleet.model_processes import SILENT_S, LiveProcesses

    store, now = _Store(), [1000.0]

    def process() -> LiveProcesses:
        return LiveProcesses(store.send, lambda: "t1", 1, clock=lambda: now[0])

    first, second = process(), process()
    assert first.probe()["status"] == "ok"  # nobody was counted yet
    await first.sign_in()
    assert first.probe()["status"] == "ok"
    await second.sign_in()
    report = second.probe()
    assert report["status"] == "degraded"
    assert report["detail"] == {"declared": 1, "live": 2}
    now[0] += SILENT_S + 1
    await second.sign_in()  # the first one ended
    assert second.probe()["status"] == "ok" and len(store.rows) == 1


@pytest.mark.spec("ARBORA-CAPACITY-R752.3")
def test_more_processes_than_places_refuse_the_start() -> None:
    from arbora.fleet.model_processes import require_places

    require_places({"m": 2}, 2)
    with pytest.raises(ValueError, match="fewer places: m"):
        require_places({"m": 2, "big": 16}, 3)


@pytest.mark.spec("ARBORA-CAPACITY-R752.3")
def test_the_process_writes_no_other_namespace() -> None:
    from arbora.mcp_server.process_send import _is_own

    assert _is_own("KvPut", {"namespace": "model.process"})
    assert not _is_own("KvPut", {"namespace": "model.route"})
