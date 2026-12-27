"""A lead with two sub-agents at once and one place at the model (ARBORA-A2A-R038.3)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from meristem.graph import RunPlan
from meristem.graph.own_settings import own_budget, own_plan
from meristem.graph.run_clock import PlacedModel
from meristem.host_ports import HostPorts
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.toolsets import FunctionToolset

from arbora import agent_runs
from arbora.api.contracts.agent_control_contracts import AgentExecutionRequest
from arbora.api.domain.agent_host.host_port_adapters import HostPortsSlot
from arbora.api.domain.fleet.throttle_service import ModelCapacity
from arbora.core.settings import RuntimeConfig
from arbora.core.tool_work import current_tool_work, tool_scope
from arbora.fleet.gated_model import ModelDoor, current_run
from arbora.fleet.model_slots import ModelObservations, ModelSlots
from arbora.run_origin import RunOriginRegistry
from arbora.security.session import use_session
from tests import program_calls
from tests._checked_agent import checked_agent
from tests._eg_fakes import service_session

pytestmark = pytest.mark.spec("ARBORA-A2A-R038.3")

#: The seconds in which the lead may work.
LIMIT = 1.0
SESSION = service_session("t", "graph")


class _OnePlace:
    async def limit_for(self, _endpoint: str) -> ModelCapacity:
        return ModelCapacity(1, "closed", 1)


class _Host:
    """Runs of checked agents over the harness; ``lead`` starts two sub-agents at once."""

    def __init__(self, sub_works: float = 0.0) -> None:
        gate: Any = _OnePlace()
        self.slots = ModelSlots(gate, ModelObservations())
        self._door = ModelDoor(self.slots, None, current_run)
        self._sub_works = sub_works
        self.ended: list[str] = []
        slot = HostPortsSlot()
        slot.bind(HostPorts(decide=self._decide, tool_scope=tool_scope))
        self._port = agent_runs.AgentRunPort(
            origins=RunOriginRegistry(), ports=slot, config=RuntimeConfig()
        )

    def _model(self, answer: Callable[..., Any]) -> PlacedModel:
        return self._door("m", FunctionModel(answer))

    async def _lead(self, said: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        if len(said) == 1:
            return ModelResponse(parts=[program_calls.part("delegate", {})])
        return ModelResponse(parts=[TextPart("both are done")])

    async def _sub(self, _said: list[ModelMessage], _info: AgentInfo) -> ModelResponse:
        await asyncio.sleep(self._sub_works)
        return ModelResponse(parts=[TextPart("done")])

    async def _decide(self, request: Any) -> RunPlan:
        if request.agent_name == "lead":
            return own_plan(
                model=self._model(self._lead),
                steps=(request.task,),
                toolsets=(FunctionToolset([self.delegate]),),
                budget=own_budget(timeout_seconds=LIMIT),
            )
        return own_plan(
            model=self._model(self._sub),
            steps=(request.task,),
            budget=own_budget(timeout_seconds=LIMIT * 20),
        )

    async def delegate(self) -> str:
        """Another client of the model is first; both sub-agents wait behind it."""
        async with self.slots.slot("m", "another"):
            subs = [asyncio.create_task(self.run(f"sub{n}")) for n in range(2)]
            await asyncio.sleep(LIMIT * 2)
        return ",".join(await asyncio.gather(*subs))

    async def run(self, name: str) -> str:
        claim = {"claimed": True, "tenant": "t", "lease_holder_ref": "w"}
        with (
            use_session(SESSION),
            agent_runs.native_run_scope(
                run_id=name,
                task_id=name,
                context_id="context",
                work_item_id=name,
                session=SESSION,
                claim={**claim, "lease_epoch": 1, "fencing_token": 1},
                definition=checked_agent(name, ()),
            ),
        ):
            request = AgentExecutionRequest(
                agent_name=name, task="go", run_id=name, allowed_tools=()
            )
            answer = await self._port.execute_agent(request, session=SESSION)
        self.ended.append(name)
        return answer.output


async def test_the_lead_loses_no_time_while_both_sub_agents_wait_for_the_one_place() -> (
    None
):
    host = _Host()
    assert await asyncio.wait_for(host.run("lead"), LIMIT * 10) == "both are done"
    assert sorted(host.ended) == ["lead", "sub0", "sub1"]
    assert host.slots.load("m") == {"in_use": 0, "waiting": 0}


async def test_a_sub_agent_that_works_uses_the_time_of_its_lead() -> None:
    from arbora.core.run_end import RunEnd, RunEnded

    with pytest.raises(RunEnded) as ended:
        await asyncio.wait_for(_Host(sub_works=LIMIT * 5).run("lead"), LIMIT * 12)
    assert ended.value.reason is RunEnd.TIME_USED_UP


async def test_a_run_that_nobody_waits_for_has_no_tool_around_it() -> None:
    from arbora.a2a.authority import WorkItemA2AAuthority

    seen: list[Any] = []

    async def run() -> None:
        seen.append(current_tool_work())

    authority = object.__new__(WorkItemA2AAuthority)
    authority._detached = set()
    around: Any = object()
    with tool_scope(around):
        authority._detach(run(), "item")
        assert current_tool_work() is around
        await asyncio.gather(*authority._detached)
    assert seen == [None]
