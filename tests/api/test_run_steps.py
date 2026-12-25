"""What a plan without a result says, and what of its steps can be read (ARBORA-A2A-R038.1)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from arbora.api.domain.mcp_server.effect_journal import _encode_outcome
from arbora.api.domain.processes.journal import RunJournal
from arbora.api.errors import _DETAIL_PROJECTORS, ArboraErrorCode
from arbora.api.invoke.audit import kept_outcome
from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import run_steps
from arbora.api.ops.processes import _replay, _Replayed
from arbora.core.connector_calls import connector_mark, mark_connector_call
from arbora.core.run_end import RUN_NOT_COMPLETED
from arbora.core.settings import RuntimeConfig
from arbora.security.operation_result import OpError
from tests.processes._support import Journal

pytestmark = pytest.mark.spec("ARBORA-A2A-R038.1")

RUN = {
    "run_id": "run-1",
    "end_reason": "TOKENS_USED_UP",
    "tasks": {
        "read": {"status": "completed", "output": {"iban": "x"}, "tool_step": {"a": 1}},
        "sum": {"status": "completed", "output": "three invoices", "tool_step": None},
        "pay": {"status": "failed", "output": None, "error": "budget"},
    },
    "steps": [
        {
            "task_id": "read",
            "outcome": "ok",
            "resolved_arguments": {"id": 1},
            "result": {"iban": "x"},
            "audit_ref": "audit:1",
        }
    ],
}


@pytest.fixture
def context(monkeypatch: pytest.MonkeyPatch) -> Any:
    journal = RunJournal(Journal())

    async def bound(_context: Any) -> RunJournal:
        return journal

    monkeypatch.setattr(run_steps, "_journal", bound)
    caller = SimpleNamespace(tenant="t", principal="person:one", request_id="r-1")
    return SimpleNamespace(caller=caller, services={"config": RuntimeConfig()})


async def _end(running: Any) -> dict[str, Any]:
    with pytest.raises(OperationRefused) as refused:
        await running
    assert refused.value.code == RUN_NOT_COMPLETED
    return dict(refused.value.details)


async def _read(context: Any, attempt: str = "run-r-1") -> dict[str, Any]:
    (op,) = run_steps.operations()
    asked = {"run_id": "run-1", "attempt": attempt}
    return await run_steps.handle_runs_steps(context, asked, op)


async def test_only_the_person_of_a_stopped_run_reads_what_it_had_finished(
    context: Any,
) -> None:
    named = {"end_reason": "TOKENS_USED_UP", "run_id": "run-1", "attempt": "run-r-1"}
    assert await _end(run_steps.require_result(context, RUN)) == named
    assert await _read(context) == {
        **named,
        "tasks": {
            "read": {"status": "completed"},
            "sum": {"status": "completed", "output": "three invoices"},
            "pay": {"status": "failed"},
        },
        "steps": [{"task_id": "read", "outcome": "ok", "audit_ref": "audit:1"}],
    }
    # The same request again tells the same end.
    again = run_steps.replayed_run(context, "run-1", "failed")
    assert await _end(again) == named
    context.caller.principal = "person:two"
    with pytest.raises(OperationRefused, match="RUN_NOT_FOUND"):
        await _read(context)


async def test_a_run_that_asked_a_server_with_secrets_keeps_no_answer(
    context: Any,
) -> None:
    with connector_mark():
        mark_connector_call(silent=True)
        await _end(run_steps.require_result(context, RUN))
    kept = await _read(context)
    assert not any("output" in step for step in kept["tasks"].values())


async def test_steps_that_can_not_be_kept_are_not_promised(
    context: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def away(_context: Any) -> Any:
        raise ConnectionError

    monkeypatch.setattr(run_steps, "_journal", away)
    end = await _end(run_steps.require_result(context, RUN))
    assert end == {"end_reason": "TOKENS_USED_UP"}


async def test_a_second_run_of_the_same_id_has_its_own_steps(context: Any) -> None:
    await _end(run_steps.require_result(context, RUN))
    context.caller.request_id = "r-2"
    with pytest.raises(OperationRefused, match="RUN_NOT_FOUND"):
        await _read(context, "run-r-2")
    later = {**RUN, "end_reason": "TIME_USED_UP", "tasks": {}}
    assert (await _end(run_steps.require_result(context, later)))[
        "attempt"
    ] == "run-r-2"
    assert (await _read(context, "run-r-2"))["end_reason"] == "TIME_USED_UP"
    assert (await _read(context, "run-r-1"))["end_reason"] == "TOKENS_USED_UP"


async def test_an_entry_without_its_end_is_refused_as_unknown(context: Any) -> None:
    replay = _Replayed("run-1", "d", {"status": "completed"})
    assert await _end(_replay(context, replay)) == {"end_reason": "END_UNKNOWN"}


async def test_a_completed_run_is_given_on(context: Any) -> None:
    await run_steps.require_result(context, {"end_reason": "COMPLETED"})
    earlier = await run_steps.replayed_run(context, "run-1", "succeeded")
    assert (earlier["end_reason"], earlier["output"]) == ("COMPLETED", None)


def test_the_journal_of_effects_and_the_answer_name_the_end() -> None:
    """Also after a connector was asked, of which nothing else is kept."""
    named = {"end_reason": "TIME_USED_UP", "run_id": "run-1", "attempt": "run-r-1"}
    said = {**named, "output": "a part"}
    with connector_mark():
        mark_connector_call()
        stored = _encode_outcome(kept_outcome(OpError(RUN_NOT_COMPLETED, said)))
    assert stored["type"] == "error"
    assert stored["details"] == named
    assert _DETAIL_PROJECTORS[ArboraErrorCode.RUN_NOT_COMPLETED](said) == named
