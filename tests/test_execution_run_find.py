"""ARBORA-PTE-R009: a running program finds tools through the same door.

T-009: ``find_tools`` reaches arbora only through the run door with the run
credential, and runs ``fleet.catalog.search`` as the caller through the one
invoke pipeline: it answers what the caller could find directly, marks which
matches this run may call, and never widens the run. A caller without the
discovery scope finds nothing, with a typed refusal; every find counts
against the run's call cap.
"""

from __future__ import annotations

import pytest

from arbora.api.ops import composed_execution
from arbora.api.ops.composed_execution import (
    ProgramBudget,
    ProgramRunParams,
    handle_execution_run,
)
from tests._execution_support import (
    FakeGateway,
    FakeTool,
    execution_caller,
    execution_context,
)

pytestmark = pytest.mark.spec("ARBORA-PTE-R009")

_OP = composed_execution.operations()[0]

_FINDER = """
found = await find_tools("read")
try:
    await call_tool("srv/read_b", {})
    widened = True
except ToolCallRefused as refused:
    widened = refused.code
return {"found": found, "widened": widened}
"""


def _gateway() -> FakeGateway:
    return FakeGateway(
        {
            ("srv", "read_a"): FakeTool(),
            ("srv", "read_b"): FakeTool(),
            ("srv", "write_c"): FakeTool(),
        }
    )


async def test_a_program_finds_the_callers_tools_and_cannot_widen_the_run() -> None:
    gateway = _gateway()
    caller = execution_caller(scopes=frozenset({"mcp:delegate", "mcp:discover"}))
    context = execution_context(gateway=gateway, caller=caller)
    outcome = await handle_execution_run(
        context,
        ProgramRunParams(program=_FINDER, tool_names=["srv/read_a"]).model_dump(
            mode="json"
        ),
        _OP,
    )
    result = outcome["value"]["result"]
    assert result["found"] == [
        {"tool": "srv/read_a", "description": "read_a", "callable": True},
        {"tool": "srv/read_b", "description": "read_b", "callable": False},
    ]
    assert result["widened"] == "UNKNOWN_TOOL"
    assert [search["query"] for search in gateway.searches] == ["read"]
    assert gateway.calls == []


async def test_find_without_the_discovery_scope_refuses_and_counts_against_the_cap() -> (
    None
):
    gateway = _gateway()
    context = execution_context(gateway=gateway)
    program = (
        "try:\n"
        "    await find_tools('read')\n"
        "    first = 'found'\n"
        "except ToolCallRefused as refused:\n"
        "    first = refused.code\n"
        "try:\n"
        "    await find_tools('read')\n"
        "    second = 'found'\n"
        "except ToolCallRefused as refused:\n"
        "    second = refused.code\n"
        "return [first, second]\n"
    )
    params = ProgramRunParams(
        program=program,
        tool_names=["srv/read_a"],
        budget=ProgramBudget(max_tool_calls=1),
    ).model_dump(mode="json")
    outcome = await handle_execution_run(context, params, _OP)
    first, second = outcome["value"]["result"]
    assert first == "SCOPE_REQUIRED"
    assert second == "RESOURCE_LIMIT"
    assert gateway.searches == []
