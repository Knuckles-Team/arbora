"""A person pauses and resumes a running agent through served operations (ARBORA-CAPACITY-R756)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import agents
from arbora.api.registry import Effect, Idempotency
from arbora.fleet.gated_model import GatedModel
from arbora.fleet.model_slots import ModelObservations, ModelSlots
from arbora.fleet.run_pauses import RunPauses


class Port:
    """The caller's own running agents: other owners' runs are never in this list."""

    def __init__(self, runs: list[str], pauses: RunPauses) -> None:
        self.runs, self.pauses = runs, pauses

    async def running(self, context, *, identity):
        return [
            SimpleNamespace(
                run_id=run, state="paused" if self.pauses.is_paused(run) else "running"
            )
            for run in self.runs
        ]


def _context(runs: list[str], pauses: RunPauses):
    from arbora.api.ops.ports import PORTS_BINDING, OperationPorts

    ports = OperationPorts(running_agents=Port(runs, pauses), run_identity=object())
    return SimpleNamespace(services={PORTS_BINDING: ports, "run_pauses": pauses})


async def _call(context, op_id: str, run_id: str):
    op = SimpleNamespace(id=op_id)
    out = await agents.handle_run_control(context, {"run_id": run_id}, op)
    return out["value"]


@pytest.mark.spec("ARBORA-CAPACITY-R756")
async def test_pause_and_resume_change_the_next_read_and_refuse_wrong_transitions() -> (
    None
):
    pauses = RunPauses()
    context = _context(["run-1"], pauses)
    assert await _call(context, "agents.tasks.pause", "run-1") == {
        "run_id": "run-1",
        "state": "paused",
    }
    states = [
        a.state
        for a in await context.services["operation_ports"].running_agents.running(
            context, identity=None
        )
    ]
    assert states == ["paused"]
    with pytest.raises(OperationRefused) as again:
        await _call(context, "agents.tasks.pause", "run-1")
    assert again.value.code == "CONFLICT"
    assert (await _call(context, "agents.tasks.resume", "run-1"))["state"] == "running"
    with pytest.raises(OperationRefused) as idle:
        await _call(context, "agents.tasks.resume", "run-1")
    assert idle.value.code == "CONFLICT"


@pytest.mark.spec("ARBORA-CAPACITY-R756")
async def test_a_run_the_caller_does_not_own_or_that_ended_is_not_found() -> None:
    pauses = RunPauses()
    context = _context(["mine"], pauses)  # another owner's run is not in this list
    for op_id in ("agents.tasks.pause", "agents.tasks.resume"):
        with pytest.raises(OperationRefused) as refused:
            await _call(context, op_id, "theirs")
        assert refused.value.code == "NOT_FOUND"
    assert not pauses.is_paused("theirs")


@pytest.mark.spec("ARBORA-CAPACITY-R756")
def test_the_controls_are_registered_as_audited_idempotent_writes_and_no_prioritise() -> (
    None
):
    from arbora.api.ops.registry_factory import get_registry

    registry = get_registry()
    for op_id in ("agents.tasks.pause", "agents.tasks.resume"):
        op = registry[op_id]
        assert op.effect is Effect.WRITE and op.idempotency is Idempotency.KEY_REQUIRED
        assert op.audit.name == "EVENT"
    # Re-prioritising needs the engine admission queue; it is not served.
    assert registry.get("agents.tasks.prioritise") is None


@pytest.mark.spec("ARBORA-CAPACITY-R756")
async def test_a_paused_run_holds_at_its_next_model_request_until_resumed() -> None:
    from pydantic_ai.messages import ModelRequest
    from pydantic_ai.models import ModelRequestParameters
    from pydantic_ai.models.test import TestModel

    class Gate:
        async def limit_for(self, endpoint):
            from arbora.api.domain.fleet.throttle_service import ModelCapacity

            return ModelCapacity(4, "closed", 4)

    pauses = RunPauses()
    model = GatedModel(
        TestModel(),
        endpoint="ep",
        slots=ModelSlots(Gate(), ModelObservations()),
        pauses=pauses,
        run_of=lambda: "run-1",
    )
    pauses.pause("run-1")
    call = asyncio.ensure_future(
        model.request(
            [ModelRequest.user_text_prompt("hi")], None, ModelRequestParameters()
        )
    )
    await asyncio.sleep(0.05)
    assert not call.done()
    pauses.resume("run-1")
    await asyncio.wait_for(call, 2)
