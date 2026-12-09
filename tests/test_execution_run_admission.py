"""ARBORA-PTE-R002: the admitted tool set is the only tool set.

T-002/T-005: admission is computed at invoke time through the gateway's own
admission (the projection the catalog operations use); a requested subset is
intersected and never expands it; a name outside the admitted set refuses
``UNKNOWN_TOOL`` and nothing spawns; program text cannot widen the exposed
set and no registration surface exists inside execution.
"""

from __future__ import annotations

from typing import Any

import pytest

from arbora.api.invoke.pipeline import OperationRefused
from arbora.api.ops import composed_execution
from arbora.api.ops.composed_execution import ProgramRunParams, handle_execution_run
from arbora.execution.supervisor import WorkerOutcome
from tests._execution_support import FakeGateway, FakeTool, execution_context

pytestmark = pytest.mark.spec("ARBORA-PTE-R002")

_OP = composed_execution.operations()[0]


class _SpySupervisor:
    """Records every spawn the handler attempts; proves refusal-before-spawn."""

    calls: list[dict[str, Any]] = []

    def __init__(self) -> None:
        pass

    async def run(self, **kwargs: Any) -> WorkerOutcome:
        _SpySupervisor.calls.append(kwargs)
        return WorkerOutcome(status="done", result=None)


@pytest.fixture
def spy_supervisor(monkeypatch: pytest.MonkeyPatch) -> type[_SpySupervisor]:
    _SpySupervisor.calls = []
    monkeypatch.setattr(composed_execution, "WorkerSupervisor", _SpySupervisor)
    return _SpySupervisor


async def test_non_admitted_tool_name_refuses(
    spy_supervisor: type[_SpySupervisor],
) -> None:
    gateway = FakeGateway({("srv", "read_a"): FakeTool()})
    context = execution_context(gateway=gateway)
    params = ProgramRunParams(
        program="return 1", tool_names=["srv/read_a", "srv/outside"]
    ).model_dump(mode="json")
    with pytest.raises(OperationRefused) as refusal:
        await handle_execution_run(context, params, _OP)
    assert refusal.value.code == "UNKNOWN_TOOL"
    assert refusal.value.details["tool"] == "srv/outside"
    # Refusal before spawn: nothing was launched, nothing executed.
    assert spy_supervisor.calls == []
    assert gateway.calls == []


async def test_a_malformed_name_is_outside_the_set_and_spawns_nothing(
    spy_supervisor: type[_SpySupervisor],
) -> None:
    gateway = FakeGateway({("srv", "read_a"): FakeTool()})
    context = execution_context(gateway=gateway)
    params = ProgramRunParams(program="return 1", tool_names=["read_a"]).model_dump(
        mode="json"
    )
    with pytest.raises(OperationRefused) as refusal:
        await handle_execution_run(context, params, _OP)
    assert refusal.value.code == "UNKNOWN_TOOL"
    assert gateway.effect_calls == []
    assert spy_supervisor.calls == []


async def test_two_admitted_tools_compose_and_the_set_is_the_requested_subset() -> None:
    gateway = FakeGateway(
        {
            ("srv", "read_a"): FakeTool(result={"a": 1}),
            ("srv", "read_b"): FakeTool(result={"b": 2}),
            ("srv", "read_c"): FakeTool(result={"c": 3}),
        }
    )
    context = execution_context(gateway=gateway)
    # The program reports the surface it was actually given.
    program = "return sorted(TOOLS)"
    params = ProgramRunParams(
        program=program, tool_names=["srv/read_a", "srv/read_b"]
    ).model_dump(mode="json")
    outcome = await handle_execution_run(context, params, _OP)
    assert outcome["value"]["result"] == ["srv/read_a", "srv/read_b"]
    # The admitted third tool was requested by nobody and stays out.
    assert gateway.calls == []
    assert gateway.effect_calls == [("srv", "read_a"), ("srv", "read_b")]


async def test_program_text_cannot_widen_the_exposed_set() -> None:
    gateway = FakeGateway({("srv", "read_a"): FakeTool(result={"a": 1})})
    context = execution_context(gateway=gateway)
    program = (
        "try:\n"
        "    await call_tool('srv/read_c', {})\n"
        "except Exception as exc:\n"
        "    return getattr(exc, 'code', type(exc).__name__)\n"
        "return 'unreachable'\n"
    )
    params = ProgramRunParams(program=program, tool_names=["srv/read_a"]).model_dump(
        mode="json"
    )
    outcome = await handle_execution_run(context, params, _OP)
    # The unbound name never reaches the gateway; the worker refuses it.
    assert outcome["value"]["result"] == "UNKNOWN_TOOL"
    assert gateway.calls == []
    assert gateway.effect_calls == [("srv", "read_a")]
