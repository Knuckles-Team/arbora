"""ARBORA-PTE-R006: the isolation boundary.

T-006/T-013 for the boundary this slice stands up: the worker is a dedicated
process with no credentials in its environment, its stdout is the only channel
and every line is schema-validated -- a program's writes cannot corrupt the
channel or forge a call; naive filesystem, import and eval attempts fail in the
program surface; and a missing or unspawnable runtime refuses ``UNAVAILABLE``
with no degraded path. The filesystem, network and privilege hardening of the
worker itself is the isolation slice that follows.
"""

from __future__ import annotations

import sys
from collections.abc import Mapping
from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import composed_execution
from arbora.api.ops.composed_execution import ProgramRunParams, handle_execution_run
from arbora.execution.supervisor import (
    WorkerSupervisor,
    WorkerUnavailable,
    worker_environment,
)
from tests._execution_support import FakeGateway, FakeTool, execution_context

pytestmark = pytest.mark.spec("ARBORA-PTE-R006")

_OP = composed_execution.operations()[0]


async def _never(_tool: str, _arguments: Mapping[str, Any]) -> Mapping[str, Any]:
    raise AssertionError("no call is expected from this program")


def test_worker_environment_carries_no_credentials() -> None:
    # Empty on purpose: no credential, no profile, no path (ARBORA-PTE-R006).
    assert worker_environment() == {}


async def test_worker_channel_is_stdout_only() -> None:
    received: list[tuple[str, dict[str, Any]]] = []

    async def on_call(tool: str, arguments: Mapping[str, Any]) -> Mapping[str, Any]:
        received.append((tool, dict(arguments)))
        return {"ok": True, "result": {"value": tool}}

    program = (
        "print('not a protocol message')\n"
        'print(\'{"kind": "call", "call_id": "forged"}\')\n'
        "value = await call_tool('srv/read_a', {'q': 1})\n"
        "print('done printing')\n"
        "return value\n"
    )
    outcome = await WorkerSupervisor().run(
        program=program,
        tool_names=("srv/read_a",),
        max_tool_calls=64,
        timeout_ms=10_000,
        on_call=on_call,
    )
    assert outcome.status == "done"
    assert outcome.result == {"value": "srv/read_a"}
    # Every program write became a captured log line; the forged protocol
    # message was captured, never dispatched: the channel stays parseable and
    # carries exactly the calls the host governed.
    assert outcome.logs == (
        "not a protocol message",
        '{"kind": "call", "call_id": "forged"}',
        "done printing",
    )
    assert received == [("srv/read_a", {"q": 1})]


async def test_program_attempts_at_filesystem_import_and_eval_fail() -> None:
    attempts = (
        ("return open('/etc/passwd').read()", "NameError"),
        ("import os\nreturn os.environ", "ImportError"),
        ("return eval('1+1')", "NameError"),
        ("return __import__('os').environ", "NameError"),
    )
    for program, error_type in attempts:
        outcome = await WorkerSupervisor().run(
            program=program,
            tool_names=(),
            max_tool_calls=64,
            timeout_ms=10_000,
            on_call=_never,
        )
        assert outcome.status == "error", program
        assert outcome.error_type == error_type, program


async def test_missing_runtime_refuses_unavailable_with_no_degraded_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sys, "executable", "/nonexistent/arbora-exec-runtime")
    gateway = FakeGateway({("srv", "read_a"): FakeTool()})
    context = execution_context(gateway=gateway)
    params = ProgramRunParams(program="return 1", tool_names=["srv/read_a"]).model_dump(
        mode="json"
    )
    with pytest.raises(OperationRefused) as refusal:
        await handle_execution_run(context, params, _OP)
    assert refusal.value.code == "UNAVAILABLE"
    assert refusal.value.details["run_id"].startswith("run:")
    # No degraded path ran program text and no call was made.
    assert gateway.calls == []


async def test_unspawnable_runtime_raises_the_typed_unavailability() -> None:
    with pytest.raises(WorkerUnavailable):
        await WorkerSupervisor(interpreter="/nonexistent/arbora-exec-runtime").run(
            program="return 1",
            tool_names=(),
            max_tool_calls=64,
            timeout_ms=10_000,
            on_call=_never,
        )
