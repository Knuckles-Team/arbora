"""The flag and friction tools every harness run binds are served natively."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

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


def test_each_tool_calls_its_served_operation_through_act() -> None:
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
    assert [verb for verb, _ in calls] == ["act", "act"]
    assert calls[0][1]["op"] == "knowledge.flag.raise"
    assert calls[0][1]["params"]["run_id"] == "run-7"
    assert calls[1][1]["op"] == "skills.friction.report"
    assert calls[1][1]["params"]["op"] == "report"


def test_a_refused_call_raises_with_the_refusal_code() -> None:
    async def call_intent(verb: str, kwargs: dict[str, Any]) -> dict[str, Any]:
        return {"ok": False, "error": {"code": "POLICY_DENIED"}}

    functions = knowledge_tool_functions(call_intent, run_id="run-7")
    with pytest.raises(RuntimeError, match="POLICY_DENIED"):
        asyncio.run(functions["knowledge_flag"]("skill:demo", "wrong", "x"))
