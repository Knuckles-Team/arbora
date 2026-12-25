"""A run waits by itself when arbora asks it to come again (ARBORA-A2A-R038.3)."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Mapping
from typing import Any

import pytest
from meristem.graph.run_clock import RunClock

from arbora import agent_runs
from arbora.a2a.run_stop import RunStop
from arbora.a2a.run_worker import CANCELLED, RunWorkerRefused, refusal_text
from arbora.api.domain.agent_host.agent_refusal import AgentStartRefused
from arbora.api.errors import to_envelope
from arbora.api.invoke.pipeline import OperationRefused
from arbora.core.bypass_answers import note_bypass
from arbora.core.run_end import RunEnd, RunEnded
from arbora.core.settings import RuntimeConfig
from arbora.core.tool_work import current_tool_work, tool_scope
from arbora.fleet.gateway_ops import _refuse_unsent
from arbora.fleet.unsent import Why, unsent
from arbora.mcp_server import patient_calls, runtime
from arbora.mcp_server.harness_host import _call_intent
from arbora.mcp_server.host_caches import ToolTable
from arbora.security.process_authority import ProcessAuthority
from tests.test_native_run_scope import scope

pytestmark = pytest.mark.spec("ARBORA-A2A-R038.3")

ANSWER = {"ok": True, "result": "an answer"}


def _refused(reason: str = "connector_is_being_read", **details: Any) -> dict[str, Any]:
    return _told(OperationRefused("UNAVAILABLE", {"reason": reason, **details}))


def _told(refusal: OperationRefused) -> dict[str, Any]:
    _, told = to_envelope(refusal, request_id="r", op="fleet.call", registry_digest="d")
    return {"ok": False, "error": told["error"]}


class _Door:
    """The verb of arbora: it gives these answers, the last one again and again."""

    def __init__(self, *answers: Any) -> None:
        self.answers = list(answers)
        self.asked: list[Any] = []

    async def __call__(self, **asked: Any) -> Any:
        self.asked.append(asked)
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]


@pytest.fixture
def pauses(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The pauses that were asked for; none of them takes time."""
    taken: list[float] = []
    sleep = asyncio.sleep

    async def pause(seconds: float) -> None:
        taken.append(seconds)
        await sleep(0)

    monkeypatch.setattr(patient_calls.asyncio, "sleep", pause)
    return taken


async def _call(door: _Door, **asked: Any) -> Any:
    return await runtime._call_native_intent("ask", door, "run-1", asked)


async def test_a_run_waits_and_the_model_gets_the_answer(pauses: list[float]) -> None:
    door = _Door(
        _refused(retry_after_s=3),
        _refused("release_is_being_checked", retry_after_s=5),
        _refused("changed_while_it_was_checked"),
        ANSWER,
    )
    assert await _call(door, op="fleet.call") == ANSWER
    assert pauses == [3.0, 5.0, 4.0]
    assert len(door.asked) == 4


@pytest.mark.parametrize(
    "why", [why for why in Why if "retry_after_s" in unsent("x", why).told()]
)
async def test_a_run_waits_after_each_stop_that_passes(
    pauses: list[float], why: Why
) -> None:
    """Every stop before the send that says "come again" makes the run come again."""
    stopped = unsent("the address", why)
    with pytest.raises(OperationRefused) as refused:
        _refuse_unsent("one", "read", stopped)
    door = _Door(_told(refused.value), ANSWER)
    assert await _call(door, op="fleet.call") == ANSWER
    assert pauses == [float(stopped.told()["retry_after_s"])]


def _host(monkeypatch: pytest.MonkeyPatch, verb: Any, **bounds: Any) -> ToolTable:
    """A host with this verb, whose operator allows these bounds."""
    monkeypatch.setenv("ARBORA_RUN_BOUNDS", json.dumps(bounds))
    tools = ToolTable(ProcessAuthority(config=RuntimeConfig()))
    tools.bind_verb("ask", verb)
    return tools


@pytest.mark.parametrize("reason", ["agent_being_set_up", "agent_check_unavailable"])
async def test_a_run_waits_for_an_agent_that_can_not_start_yet(
    pauses: list[float], reason: str
) -> None:
    """The start comes again; if the agent stays away, the model reads why and goes on."""
    _, told = to_envelope(
        AgentStartRefused(reason), request_id="r", op="agents.run", registry_digest="d"
    )
    refused = {"ok": False, "error": told["error"]}
    door = _Door(refused, ANSWER)
    assert await _call(door, op="agents.run") == ANSWER
    assert len(pauses) == 1

    door = _Door(*[refused] * 60)
    assert await _call(door, op="agents.run") == refused


@pytest.mark.parametrize(
    ("bounds", "refusal", "tries"),
    [
        ({"ready_tries": 3}, _refused(), 4),
        ({"ready_tries": 0}, _refused(), 1),
        ({}, _refused(), 21),
        ({}, _refused(retry_after_s=61), 1),
        ({"ready_seconds": 70}, _refused(retry_after_s=69), 21),
    ],
)
async def test_the_wait_ends_where_the_operator_says_and_the_run_names_it(
    monkeypatch: pytest.MonkeyPatch,
    pauses: list[float],
    bounds: dict[str, Any],
    refusal: Any,
    tries: int,
) -> None:
    door = _Door(refusal)
    told: list[Any] = []
    tools = _host(monkeypatch, door, **bounds)
    with scope():
        run = agent_runs.NATIVE_RUN.get().ownership  # type: ignore[union-attr]
        with pytest.raises(RunEnded) as ended:
            await _call_intent(tools, "run-1", told.append, "ask", {"op": "fleet.call"})
    assert ended.value.reason is RunEnd.CONNECTOR_NOT_READY
    assert run.ended == [ended.value]
    assert "not ready" in refusal_text(ended.value.reason, worked=True)
    assert len(door.asked) == tries
    assert len(told) == 1, "the call stands in the events of the run"


@pytest.mark.parametrize(
    "reason", ["connector_pack_refused", "connector_does_not_answer"]
)
async def test_the_model_reads_at_once_why_a_connector_will_not_come(
    pauses: list[float], reason: str
) -> None:
    door = _Door(_refused(reason))
    with scope():
        answer = await _call(door, op="fleet.call")
    assert answer["error"]["details"]["reason"] == reason
    assert (pauses, len(door.asked)) == ([], 1)


async def test_a_stop_by_the_person_ends_the_wait_at_once() -> None:
    door, stop = _Door(_refused(retry_after_s=50)), RunStop(None)
    began = time.monotonic()

    async def run() -> None:
        async with stop.stoppable():
            await _call(door, op="fleet.call")

    working = asyncio.create_task(run())
    while not door.asked:
        await asyncio.sleep(0)
    stop.ask()
    with pytest.raises(RunWorkerRefused) as stopped:
        await working
    assert stopped.value.reason == CANCELLED
    assert time.monotonic() - began < 5
    assert len(door.asked) == 1


def _of_a_connector() -> dict[str, Any]:
    answer = _refused()
    return {**answer, "error": {**answer["error"], "source": "fleet"}}


@pytest.mark.parametrize(
    "answer",
    [ANSWER, _refused("the_engine_is_away"), _of_a_connector(), "text", None],
    ids=["an answer", "another reason", "a connector says so", "text", "nothing"],
)
async def test_nothing_else_is_repeated(answer: Any, pauses: list[float]) -> None:
    door = _Door(answer)
    assert await _call(door, op="fleet.call") == answer
    assert len(door.asked) == 1


async def test_each_try_has_a_key_of_its_own(pauses: list[float]) -> None:
    door = _Door(_refused(), _refused(), ANSWER)
    await _call(door, op="fleet.call", idempotency_key="mine")
    assert [one["idempotency_key"] for one in door.asked] == [
        "mine",
        "mine:1",
        "mine:2",
    ]


async def test_a_call_with_an_approved_plan_is_left_to_the_model(
    pauses: list[float],
) -> None:
    door = _Door(_refused())
    await _call(door, op="fleet.call", plan_ref="plan-1", execute=True)
    assert len(door.asked) == 1


async def test_a_run_that_may_not_act_any_more_sends_no_second_try(
    pauses: list[float], monkeypatch: pytest.MonkeyPatch
) -> None:
    rights = iter([None])

    async def required() -> None:
        if next(rights, "gone") == "gone":
            raise PermissionError("the run was stopped")

    monkeypatch.setattr("arbora.agent_runs.require_run_effect", required)
    door = _Door(_refused())
    with pytest.raises(PermissionError):
        await _call(door, op="fleet.call")
    assert len(door.asked) == 1


async def test_the_pause_is_no_work_of_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(patient_calls, "_PAUSE_S", 0.2)
    clock = RunClock(tool_scope=tool_scope)
    refusal: Mapping[str, Any] = _refused()
    async with clock.limited(asyncio.timeout(0.1)):
        with clock.tool():
            assert await _call(_Door(refusal, ANSWER), op="fleet.call") == ANSWER
    assert clock.held_s >= 0.2


async def test_parallel_tools_do_not_see_each_other() -> None:
    clock = RunClock(tool_scope=tool_scope)
    seen: list[Any] = []

    async def tool() -> None:
        with clock.tool():
            before = current_tool_work()
            await asyncio.sleep(0)
            seen.append(before is current_tool_work())
            seen.append(before)

    async with clock.limited(asyncio.timeout(5)):
        await asyncio.gather(tool(), tool())
    assert (seen[0], seen[2]) == (True, True)
    assert seen[1] is not seen[3]
    assert current_tool_work() is None


@pytest.mark.spec("ARBORA-BUILTIN-R096")
async def test_the_record_of_a_run_names_whose_bypass_answered() -> None:
    """Nobody was asked, so the record of the run says who let the call through."""
    events: list[dict[str, Any]] = []

    async def answered(**_asked: Any) -> Any:
        note_bypass("person:owner")
        note_bypass("person:owner")
        return ANSWER

    params = {"server": "papers-mcp", "tool": "papers_send"}
    asked = {"op": "fleet.call", "params": params}
    for door in (answered, _Door(ANSWER)):
        await runtime._call_native_intent("act", door, "run-1", asked, events.append)
    assert [event["bypass_of"] for event in events] == ["person:owner", ""]
