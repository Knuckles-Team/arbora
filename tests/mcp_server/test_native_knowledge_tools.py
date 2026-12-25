"""The flag and friction tools every harness run binds are served natively."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from arbora.api.ops.registry_factory import get_registry
from arbora.core.settings import RuntimeConfig
from arbora.mcp_server.harness_host import available_tools
from arbora.mcp_server.host_caches import ToolTable
from arbora.mcp_server.native_knowledge_tools import (
    KNOWLEDGE_TOOL_NAMES,
    knowledge_tool_functions,
)
from arbora.pin_lag.meristem import knowledge_tools as _harness_contract
from arbora.security.process_authority import ProcessAuthority

pytestmark = pytest.mark.spec("ARBORA-OPS-R950.1")


def test_the_served_tool_set_satisfies_the_harness_requirement() -> None:
    tools = ToolTable(ProcessAuthority(config=RuntimeConfig()))
    names = available_tools(tools)
    assert set(KNOWLEDGE_TOOL_NAMES) <= set(names)
    _harness_contract().require_knowledge_tools(names)


def test_each_tool_calls_its_served_operation_with_that_operations_params() -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    async def call_intent(verb: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        calls.append((verb, kwargs))
        return {"ok": True, "result": {"value": {"flag_id": "f-1", "report_id": "r-1"}}}

    functions = knowledge_tool_functions(call_intent, run_id="run-7")
    flag = asyncio.run(
        functions["knowledge_flag"]("skill:demo", "wrong", "it failed", "fix it")
    )
    report = asyncio.run(
        functions["skills_friction_report"]("skill:demo", "1", "a", "b", "c")
    )

    assert flag == "f-1" and report == "r-1"
    assert [verb for verb, _ in calls] == ["write", "write"]
    assert calls[0][1]["op"] == "knowledge.flag.raise"
    assert calls[0][1]["params"]["run_id"] == "run-7"
    assert calls[1][1]["op"] == "skills.friction.report"
    for _verb, request in calls:
        op = get_registry()[request["op"]]
        assert op.verb.value == "write"
        op.params.model_validate(request["params"])
        assert request["execute"] is True and request["idempotency_key"]


def test_a_refused_report_is_an_answer_and_ends_no_run() -> None:
    async def call_intent(verb: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        return {"ok": False, "error": {"code": "POLICY_DENIED"}}

    functions = knowledge_tool_functions(call_intent, run_id="run-7")
    answer = asyncio.run(functions["knowledge_flag"]("skill:demo", "wrong", "x"))
    assert (answer["filed"], answer["code"]) == (False, "POLICY_DENIED")


@pytest.mark.spec("ARBORA-OPS-R950.2")
def test_a_flag_that_the_engine_can_not_take_yet_is_said_plainly() -> None:
    async def call_intent(verb: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        return {"ok": False, "error": {"code": "FLAG_RUN_UNKNOWN"}}

    functions = knowledge_tool_functions(call_intent, run_id="run-7")
    answer = asyncio.run(functions["knowledge_flag"]("skill:demo", "wrong", "x"))
    assert (answer["filed"], answer["code"]) == (False, "NOT_AVAILABLE")
    assert "in this version" in answer["next"]


@pytest.mark.parametrize("fault", [KeyError("x"), PermissionError("no")])
def test_a_fault_of_a_tool_is_an_answer_and_ends_no_run(fault: Exception) -> None:
    from arbora.mcp_server.runtime import _call_native_intent

    async def verb(**_kwargs: Any) -> Any:
        raise fault

    answer = asyncio.run(_call_native_intent("ask", verb, "", {"op": "x"}))
    assert answer["ok"] is False and answer["error"]["details"] == {"tool": "ask"}
