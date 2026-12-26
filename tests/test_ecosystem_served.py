"""A served run knows its ecosystem before its first model request (ARBORA-FLEET-R170).

A whole arbora with its engine; the model is a stand-in that records what it is offered.
"""

from __future__ import annotations

import json
import time
import uuid
from typing import Any

import pytest

from tests.test_agents_start_real_engine import (
    _given,
    _operation,
    _through_run,
    _through_stream,
    pytestmark,
    stack,
)

__all__ = ["pytestmark", "stack"]


def _value(stack: dict[str, Any], op_id: str, params: dict[str, Any]) -> dict[str, Any]:
    answer = _operation(stack, op_id, params)
    assert answer.status_code == 200, answer.text
    body = answer.json()
    while "value" not in body:
        body = body["result"]
    while isinstance(body.get("value"), dict):
        body = body["value"]
    return body


def _ready_look(stack: dict[str, Any]) -> dict[str, Any]:
    """The look once the connector serves; before that it is named as not ready."""
    until = time.monotonic() + 60
    while True:
        asked = {"request": "echo a text with boot-echo"}
        look = _value(stack, "ecosystem.lookup", asked)
        if look["tools"]:
            return look
        assert "boot-echo" in look["missing"]["connectors"], look
        assert time.monotonic() < until, look
        time.sleep(0.5)


def _asking(text: str) -> str:
    return f"{text} {uuid.uuid4().hex}"


@pytest.mark.spec("ARBORA-FLEET-R170.2")
@pytest.mark.spec("ARBORA-FLEET-R170.3")
def test_a_run_is_told_what_fits_before_its_first_request(
    stack: dict[str, Any],
) -> None:
    look = _ready_look(stack)
    found = {f"{one['server']}/{one['tool']}": one for one in look["tools"]}
    assert any(name.startswith("boot-echo/") for name in found), look["record"]

    text = _asking("echo a text with boot-echo")
    _through_run(stack, text, {})
    first = _given(stack, text)[0]
    offered = {one["function"]["name"]: one["function"] for one in first["offered"]}
    for one in look["tools"]:
        function = offered[f"{one['server']}__{one['tool']}"]
        assert function["parameters"]["properties"] == one["input_schema"]["properties"]
    assert "Looked up for this request" in json.dumps(first["user"])


@pytest.mark.spec("ARBORA-FLEET-R170.1")
@pytest.mark.spec("ARBORA-FLEET-R170.11")
def test_every_door_gives_the_same_brief(stack: dict[str, Any]) -> None:
    _ready_look(stack)
    brief = _value(stack, "ecosystem.brief", {})["text"]
    assert "boot-echo" in brief
    for door in (_through_run, _through_stream):
        text = _asking("Hello!")
        door(stack, text, {})
        first = _given(stack, text)[0]
        assert brief in "\n".join(map(str, first["system"])), door.__name__


@pytest.mark.spec("ARBORA-FLEET-R170.4")
def test_an_unknown_tool_and_a_wrong_argument_are_refused_before_the_call(
    stack: dict[str, Any],
) -> None:
    look = _ready_look(stack)
    one = next(one for one in look["tools"] if one["server"] == "boot-echo")

    def refused(tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        call = {"server": "boot-echo", "tool": tool, "arguments": arguments}
        answer = _operation(stack, "fleet.call", call)
        assert answer.status_code >= 400, answer.text
        return answer.json()["error"]

    error = refused(one["tool"] + "x", {})
    assert error["code"] == "UNKNOWN_TOOL"
    assert error["details"]["nearest"][0] == f"boot-echo/{one['tool']}"
    error = refused(one["tool"], {"no_such_argument": "s3cret"})
    assert error["code"] == "INVALID_ARGUMENT"
    assert (
        error["details"]["expected_shape"].keys()
        == one["input_schema"]["properties"].keys()
    )
    assert "s3cret" not in json.dumps(error)
