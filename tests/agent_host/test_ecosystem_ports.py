"""The ports by which a run knows its ecosystem (ARBORA-FLEET-R170.3)."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from meristem.host_ports import PartRefused

from arbora.agent_host.ecosystem_ports import look_port, typed_tools

pytestmark = pytest.mark.spec("ARBORA-FLEET-R170.3")

SCHEMA = {"type": "object", "properties": {"to": {"type": "string"}}}


def _tool(server: str, tool: str, schema: Any = SCHEMA) -> dict[str, Any]:
    return {"server": server, "tool": tool, "description": "", "input_schema": schema}


def _made(tools: list[dict[str, Any]], calls: list[Any]) -> dict[str, Any]:
    async def call(run: str, verb: str, arguments: dict[str, Any]) -> str:
        calls.append((run, verb, arguments))
        return "answer"

    return {
        name: tool
        for toolset in typed_tools(call, "run-1", tools)
        for name, tool in toolset.tools.items()
    }


async def test_a_typed_call_is_the_same_act_as_by_hand() -> None:
    calls: list[Any] = []
    made = _made([_tool("mail", "send")], calls)
    tool = made["mail__send"]
    assert tool.function_schema.json_schema == SCHEMA
    call = tool.function_schema.call
    first = SimpleNamespace(tool_call_id="call-1")
    assert await call({"to": "ada"}, first) == "answer"
    await call({"to": "ada"}, first)
    await call({"to": "ada"}, SimpleNamespace(tool_call_id="call-2"))
    run, verb, arguments = calls[0]
    assert (run, verb, arguments["op"]) == ("run-1", "act", "fleet.call")
    assert arguments["params"] == {
        "server": "mail",
        "tool": "send",
        "arguments": {"to": "ada"},
    }
    keys = [sent["idempotency_key"] for _run, _verb, sent in calls]
    assert keys[0] == keys[1] != keys[2]


def test_every_tool_has_one_name_that_a_model_takes() -> None:
    tools = [
        _tool("a.b", "c"),
        _tool("a_b", "c"),
        _tool("mail", "x" * 90),
        _tool("mail", "x" * 91),
        _tool("mail", "no-schema", None),
    ]
    names = list(_made(tools, []))
    assert len(names) == 4
    assert all(len(name) <= 64 and "." not in name for name in names)


def _port(answer: dict[str, Any], given: set[str]) -> Any:
    async def call(_op: str, _params: Any, _run: str) -> dict[str, Any]:
        return answer

    async def intent(*_args: Any) -> None:
        raise AssertionError("the look calls no tool")

    return look_port(call, intent, lambda: "run-1", lambda: frozenset(given))


def _found() -> dict[str, Any]:
    value = {
        "use_cases": [],
        "agents": [],
        "tools": [_tool("mail", "send")],
        "operations": [{"op": "kg.write", "verb": "write"}],
        "missing": {},
        "record": {"tools": ["mail/send"]},
    }
    return {"outcome": "answered", "payload": {"value": value}}


async def test_only_an_agent_with_act_gets_the_tools_of_connectors() -> None:
    request = SimpleNamespace(task="send a mail")
    with_act = await _port(_found(), {"find", "act"})(request)
    without = await _port(_found(), {"find", "ask"})(request)
    assert len(with_act.toolsets) == 1
    assert without.toolsets == ()
    assert "kg.write" not in with_act.text


async def test_a_refused_look_says_so_instead_of_nothing_found() -> None:
    refused = {"outcome": "refused", "refusal_code": "SCOPE_REQUIRED"}
    with pytest.raises(PartRefused, match="SCOPE_REQUIRED"):
        await _port(refused, {"act"})(SimpleNamespace(task="hello"))
