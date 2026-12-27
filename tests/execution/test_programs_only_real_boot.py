"""Every door of a served arbora gives the model programs and no other tool (ARBORA-PTE-R007.2).

The model of this test first calls a tool by its name, as a model may that saw this way
elsewhere. Then it sends the same call in a program. The connectors stand before invented
systems that count each call that reaches them.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from functools import partial
from pathlib import Path
from typing import Any, ClassVar

import pytest

from tests.scenarios import test_agent_graph_real_boot as five
from tests.scenarios import test_program_real_boot as programs
from tests.scenarios import test_template_start_real_boot as template
from tests.scenarios import test_tree_budget_real_boot as budgets
from tests.scenarios._use_case_fleet import server_of
from tests.scenarios._use_case_named import bundled

pytestmark = [*five.pytestmark, pytest.mark.spec("ARBORA-PTE-R007.2")]

_MARK = re.compile(r"door-\w+")
#: The program tool, and the parts that steer the run itself.
_OFFERED = {"run_code", "update_plan", "final_result"}
_READ = {"server": "uptime-kuma", "tool": "uptime_kuma_get_monitors", "arguments": {}}


def _of_name(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    function = {"name": name, "arguments": json.dumps(arguments)}
    return {"id": f"call-{uuid.uuid4().hex}", "type": "function", "function": function}


def _in_code(name: str, arguments: dict[str, Any]) -> str:
    given = ", ".join(f"{key}={value!r}" for key, value in arguments.items())
    return f"await {name}({given})"


def _texts(request: dict[str, Any], role: str) -> list[str]:
    said = (one for one in request["messages"] if one["role"] == role)
    return [five.steered._text(one) for one in said]


class _Model(five._Model):
    """Calls by name, then in a program, and then says what it got."""

    lock = threading.Lock()
    #: For each conversation: the tools of each request, and what the tools answered.
    offered: ClassVar[dict[str, list[list[str]]]] = {}
    heard: ClassVar[dict[str, list[str]]] = {}

    def said(self, request: dict[str, Any]) -> dict[str, Any]:
        told, answers = " ".join(_texts(request, "user")), _texts(request, "tool")
        step = five.steered._STEP.findall(told)
        named = step or _MARK.findall(told) or ["door-program"]
        tools = [one["function"]["name"] for one in request.get("tools") or ()]
        with self.lock:
            self.offered.setdefault(named[0], []).append(tools)
            self.heard[named[0]] = answers
        if "run_code" not in tools or len(answers) == 2:
            return {"role": "assistant", "content": f"done: {answers[-1:]}"}
        name, arguments = self._wanted(named[0])
        if answers:
            name, arguments = "run_code", {"code": _in_code(name, arguments)}
        call = _of_name(name, arguments)
        return {"role": "assistant", "content": None, "tool_calls": [call]}

    def _wanted(self, named: str) -> tuple[str, dict[str, Any]]:
        if named == "door-program":
            return "read_input", {"start": len(programs._TEXT) - 100}
        read = _READ
        if named in five._TOOLS:
            step = five._TOOLS[named]
            read = {**_READ, "server": server_of(step.connector), "tool": step.tool}
        return "act", {"op": "fleet.call", "params": read, "execute": True}


def _message(text: str) -> dict[str, Any]:
    parts = [{"kind": "text", "text": text}]
    own = {"messageId": uuid.uuid4().hex, "metadata": {}}
    return {"kind": "message", "role": "user", "parts": parts, **own}


def _by_operation(person: Any) -> list[str]:
    """The way of the terminal, the pages and the applications."""
    task = budgets._started(person, {"tokens": 10**6}, "door-operation")
    assert budgets._ended(person, task["id"])["state"] == "done"
    return ["door-operation"]


def _by_a2a(person: Any) -> list[str]:
    params = {"message": _message("door-foreign"), "configuration": {"blocking": True}}
    body = {"jsonrpc": "2.0", "id": "1", "method": "message/send", "params": params}
    answer = person.asks.rpc(body)
    task = answer["result"]
    assert budgets._ended(person, task["id"])["state"] == "done", answer
    return ["door-foreign"]


def _by_graph(person: Any) -> list[str]:
    task = person.start_named(five._CASE, "Please look.", "")
    assert budgets._ended(person, task["id"])["state"] == "done"
    return list(five._TOOLS)


def _by_program(person: Any) -> list[str]:
    asked = {**programs._program(), "budget": {"tokens": 10**6}}
    answer = person._keyed(person.asks, "rlm.run", asked)["value"]
    assert answer["ok"] and programs._LAST in answer["result"], answer
    return ["door-program"]


def _is_programs_only(named: str) -> None:
    offered, heard = _Model.offered[named], _Model.heard[named]
    # A request that only chooses an agent, or that writes from results, has no program.
    working = [tools for tools in offered if "run_code" in tools]
    assert len(working) == 3, (named, offered)
    assert {name for tools in offered for name in tools} <= _OFFERED, (named, offered)
    refused, answered = heard
    assert "Unknown tool name" in refused and "run_code" in refused, (named, refused)
    assert "Unknown tool" not in answered, (named, answered)


def test_each_door_offers_the_program_tool_and_refuses_a_call_by_name(
    tmp_path: Path,
) -> None:
    gated = partial(five._gated, model=_Model)
    served = template._served(tmp_path, gated)
    with bundled([five._CASE]), served as (person, fleet, stack):
        programs._allow(stack)
        # How many calls reach a system: one for each program and none for a name.
        for door, calls in ((_by_operation, 1), (_by_a2a, 1), (_by_graph, 5)):
            before = len(fleet.calls())
            for named in door(person):
                _is_programs_only(named)
            assert len(fleet.calls()) == before + calls, (door.__name__, fleet.calls())
        for named in _by_program(person):
            _is_programs_only(named)
