"""ARBORA-PTE-R004 (slice one): the wall clock and the tool-call cap.

T-004/T-009 for the budgets this slice enforces: a run over its wall clock
terminates, settles every in-flight call and reaps the worker; a CPU-bound
program that never yields still dies at the deadline; the call cap is enforced
host-side and the 65th call never leaves the worker; a caller may lower a
budget but never raise the host ceiling. The output and memory budgets are
contract-complete and enforced by the next slice.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Mapping
from typing import Any

import pytest
from pydantic import ValidationError

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import composed_execution
from arbora.api.ops.composed_execution import (
    ProgramBudget,
    ProgramRunParams,
    handle_execution_run,
)
from arbora.execution.supervisor import WorkerSupervisor, WorkerTimeout
from tests._execution_support import FakeGateway, FakeTool, execution_context

pytestmark = pytest.mark.spec("ARBORA-PTE-R004")

_OP = composed_execution.operations()[0]


def test_budgets_lower_never_raise() -> None:
    lowered = ProgramBudget(timeout_ms=5_000, max_tool_calls=8)
    assert lowered.timeout_ms < 30_000
    assert lowered.max_tool_calls < 64
    with pytest.raises(ValidationError):
        ProgramBudget(max_tool_calls=65)
    with pytest.raises(ValidationError):
        ProgramBudget(timeout_ms=300_001)
    with pytest.raises(ValidationError):
        ProgramBudget(memory_mb=256)


async def test_wall_clock_expiry_settles_and_reaps() -> None:
    """A never-settling call settles with the cancelled exchange; the worker dies."""
    settled = False

    async def hang(_tool: str, _arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        nonlocal settled
        try:
            await asyncio.Event().wait()
        finally:
            settled = True
        raise AssertionError("unreachable: the wait never returns")

    started = time.monotonic()
    with pytest.raises(WorkerTimeout) as raised:
        await WorkerSupervisor().run(
            program="await call_tool('srv/hang', {})",
            tool_names=("srv/hang",),
            max_tool_calls=64,
            timeout_ms=300,
            on_call=hang,
        )
    elapsed = time.monotonic() - started
    # The in-flight call settled and the process was reaped, not leaked.
    assert settled
    assert raised.value.returncode is not None
    assert raised.value.timeout_ms == 300
    # Bounded by the deadline plus the grace, not by wall-clock luck.
    assert elapsed < 5.0


async def test_a_cpu_bound_program_is_killed_and_reaped() -> None:
    async def never(_tool: str, _arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        raise AssertionError("no call is expected from this program")

    with pytest.raises(WorkerTimeout) as raised:
        await WorkerSupervisor().run(
            program="x = 0\nwhile True:\n    x += 1\n",
            tool_names=(),
            max_tool_calls=64,
            timeout_ms=300,
            on_call=never,
        )
    assert raised.value.returncode is not None


async def test_expiry_refuses_the_run_with_the_deadline_and_reap_evidence() -> None:
    gateway = FakeGateway({("srv", "read_a"): FakeTool()})
    context = execution_context(gateway=gateway)
    params = ProgramRunParams(
        program="while True:\n    pass\n",
        tool_names=["srv/read_a"],
        budget=ProgramBudget(timeout_ms=300),
    ).model_dump(mode="json")
    started = time.monotonic()
    with pytest.raises(OperationRefused) as refusal:
        await handle_execution_run(context, params, _OP)
    assert refusal.value.code == "TIMEOUT"
    assert refusal.value.details["timeout_ms"] == 300
    assert refusal.value.details["worker_reaped"] is True
    assert refusal.value.details["run_id"].startswith("run:")
    assert time.monotonic() - started < 5.0


async def test_the_call_cap_is_enforced_and_the_overflow_never_leaves() -> None:
    gateway = FakeGateway({("srv", "read_a"): FakeTool()})
    context = execution_context(gateway=gateway)
    program = (
        "i = 0\n"
        "while i < 70:\n"
        "    await call_tool('srv/read_a', {'i': i})\n"
        "    i += 1\n"
        "return i\n"
    )
    params = ProgramRunParams(
        program=program,
        tool_names=["srv/read_a"],
        budget=ProgramBudget(max_tool_calls=64),
    ).model_dump(mode="json")
    with pytest.raises(OperationRefused) as refusal:
        await handle_execution_run(context, params, _OP)
    assert refusal.value.code == "RESOURCE_LIMIT"
    assert refusal.value.details["run_id"].startswith("run:")
    # Exactly the cap crossed the bridge; the overflow died inside the worker.
    assert len(gateway.calls) == 64
