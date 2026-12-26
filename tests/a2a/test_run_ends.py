"""One closed list says how a run ended, and only a completed run has a result."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from meristem.graph import (
    RunFailed,
    RunRequest,
    RunResult,
    RunStatus,
    run,
)
from meristem.graph.own_settings import own_budget, own_plan
from pydantic_ai import FunctionToolset
from pydantic_ai.messages import ModelResponse
from pydantic_ai.models.function import FunctionModel

from arbora.a2a.run_lifecycle import _refusal_message
from arbora.agent_runs import (
    AgentRunPort,
    canonical_run_statuses,
    failed_run_usage,
    replying_run_statuses,
)
from arbora.core.run_bounds import RunBounds
from arbora.core.run_end import (
    RUN_END_STATES,
    RunEnd,
    RunEnded,
    end_of,
    require_completed,
)
from arbora.mcp_server.runtime import _call_native_intent
from arbora.run_origin import RunOriginRegistry
from tests import program_calls
from tests.a2a.test_person_runs import (
    ACTIVE,
    CONFIG,
    Door,
    Events,
    authority_of,
    work,
)

pytestmark = pytest.mark.spec("ARBORA-A2A-R038")

#: What the harness and its model library write, and the reason of the record.
STOPS = {
    "budget: The next request would exceed the request_limit of 50": "REQUESTS_USED_UP",
    "budget: Exceeded the total_tokens_limit of 9 (total_tokens=10)": "TOKENS_USED_UP",
    "budget: Exceeded the output_tokens_limit of 9 (output_tokens=10)": "TOKENS_USED_UP",
    "budget: The next tool call would exceed the tool_calls_limit of 5": "TOOL_CALLS_USED_UP",
    "budget: run timed out": "TIME_USED_UP",
    "budget: run waited too long": "WAITED_TOO_LONG",
    "budget: run was open too long": "OPEN_TOO_LONG",
    "budget: the answer of the model was cut off at its length limit": "ANSWER_CUT_OFF",
    "budget: the same call of act was refused again and again": "REFUSED_AGAIN",
    "budget: something new": "BOUND_MET",
    None: "BOUND_MET",
}


def _result(status: Any, error: str | None = None) -> SimpleNamespace:
    usage = {"requests": 3, "tool_calls": 0, "input_tokens": 5, "output_tokens": 2}
    return SimpleNamespace(status=status, error=error, output="a part", usage=usage)


def test_each_reason_has_exactly_one_state() -> None:
    assert set(RUN_END_STATES) == set(RunEnd)
    good = [reason for reason, state in RUN_END_STATES.items() if state == "succeeded"]
    assert good == [RunEnd.COMPLETED]


def test_each_status_of_the_harness_is_known() -> None:
    open_ones = {"pending", "running", "cancelling"}
    for status in canonical_run_statuses():
        known = end_of(status) is not RunEnd.END_UNKNOWN
        assert known is (status not in open_ones), status


@pytest.mark.parametrize("said", list(STOPS))
def test_a_run_stopped_at_a_bound_has_no_result(said: str | None) -> None:
    with pytest.raises(RunEnded) as ended:
        require_completed(_result("stopped_budget", said))
    assert ended.value.reason == STOPS[said]
    assert ended.value.state == "failed"


@pytest.mark.parametrize(
    ("status", "reason", "state"),
    [
        ("failed", "RUN_FAILED", "failed"),
        ("stopped_requested", "STOPPED_BY_RULE", "failed"),
        ("stopped_cancelled", "RUN_CANCELLED", "cancelled"),
        ("running", "END_UNKNOWN", "failed"),
        ("a new one", "END_UNKNOWN", "failed"),
        (None, "END_UNKNOWN", "failed"),
    ],
)
def test_every_other_end_is_no_result_either(
    status: str | None, reason: str, state: str
) -> None:
    with pytest.raises(RunEnded) as ended:
        require_completed(_result(status))
    assert (ended.value.reason, ended.value.state) == (reason, state)


def test_a_completed_run_is_handed_on() -> None:
    result = _result("completed")
    assert require_completed(result) is result


def test_only_a_completed_run_has_a_reply_to_read_again() -> None:
    assert replying_run_statuses() == {"completed"}


@pytest.mark.parametrize("reason", [r for r in RunEnd if r is not RunEnd.COMPLETED])
def test_the_person_reads_why_the_run_ended(reason: RunEnd) -> None:
    from arbora.a2a.run_worker import _TEXT, CLAIM_REFUSED

    text = _refusal_message("task", None, reason)["parts"][0]["text"]
    assert text.startswith(_TEXT[reason])
    assert _TEXT[reason] != _TEXT[CLAIM_REFUSED]


def test_the_usage_of_a_stopped_run_is_kept() -> None:
    ended = RunEnded(RunEnd.TIME_USED_UP, _result("stopped_budget").usage)
    kept = failed_run_usage(ended, "run-1")
    assert kept is not None and kept["requests"] == 3


class _Harness:
    """The real run loop, with a model that wants a tool for ever.

    The stand-in for the store of events takes no stream, so none is given.
    """

    async def execute_agent(
        self, request: Any, *, session: Any, stream_observer: Any = None
    ) -> Any:
        async def answer(_messages: Any, _info: Any) -> ModelResponse:
            return ModelResponse(parts=[program_calls.part("look", {})])

        async def look() -> str:
            return "more"

        return await run(
            RunRequest(task=request.task, run_id=request.run_id),
            plan=own_plan(
                model=FunctionModel(answer),
                steps=("t",),
                toolsets=(FunctionToolset([look]),),
                budget=own_budget(request_limit=2),
            ),
        )


class _NotReady:
    """The real run loop, with a tool whose connector stays unread."""

    async def execute_agent(
        self, request: Any, *, session: Any, stream_observer: Any = None
    ) -> Any:
        async def answer(_messages: Any, _info: Any) -> ModelResponse:
            return ModelResponse(
                parts=[program_calls.part("ask", {"op": "fleet.call"})]
            )

        async def verb(**_asked: Any) -> Any:
            details = {"reason": "connector_is_being_read", "retry_after_s": 1}
            error = {"code": "UNAVAILABLE", "source": "arbora", "details": details}
            return {"ok": False, "error": error}

        async def ask(op: str) -> Any:
            asked, bounds = {"op": op}, RunBounds(ready_tries=1)
            return await _call_native_intent(
                "ask", verb, request.run_id, asked, bounds=bounds
            )

        return await run(
            RunRequest(task=request.task, run_id=request.run_id),
            plan=own_plan(
                model=FunctionModel(answer),
                steps=("t",),
                toolsets=(FunctionToolset([ask]),),
            ),
        )


@pytest.mark.asyncio
@pytest.mark.spec("ARBORA-A2A-R038.3")
async def test_a_run_whose_connector_was_not_ready_says_so() -> None:
    door, (state, reason, text) = await _recorded(_NotReady())
    assert door.log[-1] == "commit:failed"
    assert (state, reason) == ("failed", "CONNECTOR_NOT_READY")
    assert "was not ready" in text


class _CutOff:
    """A harness that names an answer that the model cut off."""

    async def execute_agent(
        self, request: Any, *, session: Any, stream_observer: Any = None
    ) -> Any:
        said = (
            "budget: the answer of the model was cut off at its length limit. Consider"
        )
        return RunResult(
            request.run_id, "a part", RunStatus.STOPPED_BUDGET, 1, {}, error=said
        )


async def _recorded(executor: Any) -> tuple[Door, Any]:
    """The item and the last event of a run through arbora's port and the harness."""
    door, events = Door(), Events()
    port = AgentRunPort(executor, origins=RunOriginRegistry(), config=CONFIG)
    await work(authority_of(door, port, lambda: ACTIVE, events), door)
    return door, events.seen[-1]


@pytest.mark.asyncio
async def test_a_run_cut_off_at_a_bound_is_recorded_as_failed() -> None:
    door, (state, reason, text) = await _recorded(_Harness())
    assert door.log == ["claim", "commit:failed"]
    assert (state, reason) == ("failed", "REQUESTS_USED_UP")
    assert "the number of its model requests" in text


@pytest.mark.asyncio
async def test_a_run_whose_answer_was_cut_off_is_recorded_as_failed() -> None:
    door, (state, reason, _text) = await _recorded(_CutOff())
    assert door.log == ["claim", "commit:failed"]
    assert (state, reason) == ("failed", "ANSWER_CUT_OFF")


class _Filtered:
    """A harness whose run failed, because the model did not end its answer itself."""

    async def execute_agent(
        self, request: Any, *, session: Any, stream_observer: Any = None
    ) -> Any:
        said = "AnswerFiltered: the answer of the model was ended by its content filter"
        raise RunFailed(
            RunResult(request.run_id, "", RunStatus.FAILED, 1, {}, error=said)
        )


@pytest.mark.asyncio
async def test_a_run_whose_answer_was_filtered_says_so() -> None:
    door, (state, reason, _text) = await _recorded(_Filtered())
    assert door.log == ["claim", "commit:failed"]
    assert (state, reason) == ("failed", "ANSWER_FILTERED")


def test_an_answer_that_an_error_ended_has_its_own_reason() -> None:
    said = "AnswerBroken: the answer of the model was ended by an error"
    assert end_of("failed", said) is RunEnd.ANSWER_BROKEN
    assert end_of("completed", said) is RunEnd.COMPLETED
