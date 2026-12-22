"""ARBORA-PTE-R004: the budgets become the code step sandbox's limits.

T-004/T-009: a run over its wall clock ends, settles every in-flight call and
leaves no process, refusing ``TIMEOUT``; a memory end refuses
``RESOURCE_LIMIT``, distinct from the timeout; the run door refuses the call
past the cap with no effect; a caller may lower a budget but never raise the
host ceiling.
"""

from __future__ import annotations

import asyncio
import os
import signal
from types import SimpleNamespace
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
from arbora.api.registry import Effect
from tests._execution_support import FakeGateway, FakeTool, execution_context

pytestmark = pytest.mark.spec("ARBORA-PTE-R004")

_OP = composed_execution.operations()[0]


def _params(program: str, tools: list[str], **budget: Any) -> dict[str, Any]:
    return ProgramRunParams(
        program=program, tool_names=tools, budget=ProgramBudget(**budget)
    ).model_dump(mode="json")


class _SandboxSpy:
    """Keeps every sandbox the handler builds, to prove disposal afterwards."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.sandboxes: list[Any] = []
        #: Set, it holds back the wall clock, which otherwise also counts the start of
        #: the sandbox: a slow host then ends the program before its first statement.
        self.clock_starts: asyncio.Event | None = None
        #: Set, the process of the sandbox is stopped before it can start the program.
        self.never_starts = False
        run_code_step, program_sandbox = composed_execution._code_step()

        def recording(*args: Any, **kwargs: Any) -> Any:
            sandbox = program_sandbox.ProgramSandbox(*args, **kwargs)
            self.sandboxes.append(sandbox)
            wait = sandbox.wait

            async def waits(**limits: Any) -> Any:
                await self.before_the_clock(sandbox.pid)
                return await wait(**limits)

            sandbox.wait = waits
            return sandbox

        module = SimpleNamespace(**vars(program_sandbox))
        module.ProgramSandbox = recording
        monkeypatch.setattr(
            composed_execution, "_code_step", lambda: (run_code_step, module)
        )

    async def before_the_clock(self, pid: int) -> None:
        if self.never_starts:
            os.kill(pid, signal.SIGSTOP)
        if self.clock_starts is not None:
            await self.clock_starts.wait()

    def assert_disposed(self) -> None:
        assert self.sandboxes
        for sandbox in self.sandboxes:
            with pytest.raises(ProcessLookupError):
                os.kill(sandbox.pid, 0)
            assert not sandbox.workdir.exists()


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


async def test_wall_clock_expiry_settles_and_reaps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A never-settling call settles when the run ends; no process is left."""
    spy = _SandboxSpy(monkeypatch)
    gateway = FakeGateway({("srv", "hang"): FakeTool(effect=Effect.READ, hang=True)})
    context = execution_context(gateway=gateway)
    spy.clock_starts = gateway.hanging = asyncio.Event()
    with pytest.raises(OperationRefused) as refusal:
        await handle_execution_run(
            context,
            _params("await call_tool('srv/hang', {})", ["srv/hang"], timeout_ms=500),
            _OP,
        )
    assert refusal.value.code == "TIMEOUT"
    assert refusal.value.details["timeout_ms"] == 500
    assert refusal.value.details["sandbox_disposed"] is True
    assert refusal.value.details["run_id"].startswith("run:")
    # The in-flight call settled and the sandbox left nothing behind.
    assert gateway.settled == [("srv", "hang")]
    spy.assert_disposed()


async def test_the_wall_clock_counts_the_start_of_the_sandbox(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A program that does nothing times out when its sandbox does not come up."""
    spy = _SandboxSpy(monkeypatch)
    spy.never_starts = True
    context = execution_context(gateway=FakeGateway({("srv", "read_a"): FakeTool()}))
    with pytest.raises(OperationRefused) as refusal:
        await handle_execution_run(
            context, _params("pass", ["srv/read_a"], timeout_ms=500), _OP
        )
    assert refusal.value.code == "TIMEOUT"
    spy.assert_disposed()


async def test_a_cpu_bound_program_ends_at_the_deadline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spy = _SandboxSpy(monkeypatch)
    context = execution_context(gateway=FakeGateway({("srv", "read_a"): FakeTool()}))
    with pytest.raises(OperationRefused) as refusal:
        await handle_execution_run(
            context,
            _params("x = 0\nwhile True:\n    x += 1\n", ["srv/read_a"], timeout_ms=300),
            _OP,
        )
    assert refusal.value.code == "TIMEOUT"
    spy.assert_disposed()


async def test_a_memory_end_is_distinct_from_a_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spy = _SandboxSpy(monkeypatch)
    context = execution_context(gateway=FakeGateway({("srv", "read_a"): FakeTool()}))
    with pytest.raises(OperationRefused) as refusal:
        await handle_execution_run(
            context,
            _params("blob = bytearray(1024 * 1024 * 1024)\n", ["srv/read_a"]),
            _OP,
        )
    assert refusal.value.code == "RESOURCE_LIMIT"
    assert refusal.value.details["field"] == "memory_mb"
    spy.assert_disposed()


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
    with pytest.raises(OperationRefused) as refusal:
        await handle_execution_run(
            context, _params(program, ["srv/read_a"], max_tool_calls=64), _OP
        )
    assert refusal.value.code == "RESOURCE_LIMIT"
    assert refusal.value.details["run_id"].startswith("run:")
    # Exactly the cap reached the gateway; the door refused the overflow.
    assert len(gateway.calls) == 64


async def test_output_past_the_cap_fails_the_run() -> None:
    context = execution_context(gateway=FakeGateway({("srv", "read_a"): FakeTool()}))
    with pytest.raises(OperationRefused) as refusal:
        await handle_execution_run(
            context,
            _params("return 'x' * 5000", ["srv/read_a"], max_output_chars=1_000),
            _OP,
        )
    assert refusal.value.code == "RESOURCE_LIMIT"
    assert refusal.value.details["field"] == "output"
