"""A model may propose many parts: the capacity and the bounds hold them, no fixed number.

ARBORA-CAPACITY-R752.1 and ARBORA-A2A-R043. The model is scripted and no engine judges a
right here; these tests prove who waits, what is counted, and that a stop ends everything.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from typing import Any, cast

import pytest
from pydantic_ai.models.function import FunctionModel

from arbora.agent_runs import step_gate
from arbora.api.domain.fleet.throttle_service import ModelCapacity
from arbora.core.run_graph import GraphStep, RunGraph, StepAgent
from arbora.fleet.gated_model import ModelDoor, current_run
from arbora.fleet.model_slots import ModelObservations, ModelSlots
from arbora.run_pauses import RunPauses
from tests.a2a.test_agent_steps import GRAPH_KEY, children, served, start, text_of
from tests.fleet.test_tree_pause import until

__all__ = ["served"]

pytestmark = [
    pytest.mark.real_agent_check,
    pytest.mark.spec("ARBORA-CAPACITY-R752.1"),
    pytest.mark.spec("ARBORA-A2A-R043"),
]

PARTS, PLACES = 80, 4


class _Limit:
    endpoint = ""

    async def limit_for(self, endpoint: str) -> ModelCapacity:
        self.endpoint = endpoint
        return ModelCapacity(PLACES, "closed", PLACES)


def _parts() -> RunGraph:
    names = [f"part-{number}" for number in range(PARTS)]
    parts = [
        GraphStep(name, name, f"Do {name}.", (), StepAgent(f"a/{name}", "template"))
        for name in names
    ]
    answer = GraphStep("answer", "Answer", "Write the answer.", tuple(names))
    return RunGraph("agent_plan:parts", (*parts, answer))


@pytest.fixture
def host(served: Any, monkeypatch: pytest.MonkeyPatch) -> Any:
    """Four places at the model, and two requests for each run."""
    monkeypatch.setenv("ARBORA_RUN_BOUNDS", json.dumps({"requests": 2}))
    served.limit = limit = _Limit()
    served.model = served.told
    slots = ModelSlots(
        cast(Any, limit), ModelObservations(), entry_of=lambda _name: {}, processes=1
    )
    pauses = RunPauses(served.authority.work_engine, poll_s=0.01)
    served.authority.runs._pauses = pauses
    door = ModelDoor(slots, pauses, current_run)
    ports = served.authority._ports
    ports.bind(
        replace(
            ports.ports,
            models=lambda name: door(name, FunctionModel(served.model)),
            step_gate=step_gate,
        )
    )
    served.slots = slots
    return served


async def test_eighty_parts_wait_for_a_place_and_each_is_done_once(host: Any) -> None:
    task = await asyncio.wait_for(start(host, _parts()), 60)
    assert task.status.state.value == "completed"
    assert max(map(len, host.told.together)) == PLACES
    assert {row["status"] for row in children(host).values()} == {"succeeded"}
    assert len(children(host)) == PARTS
    asked = [name for name, _text in host.told.asked]
    assert len(asked) == len({*asked}) == PARTS + 1
    # Nothing was left out without a word: the answer names no missing step.
    assert text_of(task) == "found by arbora"
    assert all(f"found by a/part-{n}" in host.told.of("arbora") for n in range(PARTS))


async def test_a_part_that_asks_too_often_ends_by_its_own_bound(host: Any) -> None:
    from pydantic_ai.messages import ModelResponse, ToolCallPart

    async def asks_again(messages: Any, info: Any) -> Any:
        said = await host.told(messages, info)
        if said.parts[0].content != "found by a/part-7":
            return said
        return ModelResponse(parts=[ToolCallPart("no_such_tool", {})])

    host.model = asks_again
    task = await asyncio.wait_for(start(host, _parts()), 60)
    asked = [name for name, _text in host.told.asked]
    assert asked.count("a/part-7") == 2 and len(asked) == PARTS + 2
    assert "- part-7 (a/part-7): " in text_of(task)
    states = [row["status"] for row in children(host).values()]
    assert (states.count("failed"), states.count("succeeded")) == (1, PARTS - 1)


async def test_a_stop_ends_the_parts_at_work_and_those_that_wait(host: Any) -> None:
    running = asyncio.create_task(start(host, _parts()))
    await until(lambda: len(host.told.asked) > PLACES)
    endpoint = host.limit.endpoint
    assert host.slots.load(endpoint)["waiting"] > PLACES
    rows = host.engine.work_items.rows
    [top] = [key for key, row in rows.items() if GRAPH_KEY in row["metadata"]]
    assert await host.authority.runs.stops.stop(top, wait_s=20)
    task = await asyncio.wait_for(running, 20)
    assert task.status.state.value == "canceled"
    assert not {row["status"] for row in rows.values()} & {"leased", "ready"}
    asked = len(host.told.asked)
    await asyncio.sleep(0.3)
    assert len(host.told.asked) == asked < PARTS
    assert host.slots.load(endpoint) == {"in_use": 0, "waiting": 0}
