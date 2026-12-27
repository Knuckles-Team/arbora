"""A steered model for the use cases: ``python _use_case_model.py <port> <cases.json>``.

It makes the calls that the message of the person orders, one after the other, and then
names the values that the connectors gave. It proves the way from the person to the systems and back.
It proves nothing about how well an agent works: only a real model does that.
"""

from __future__ import annotations

import ast
import contextlib
import http.server
import json
import os
import re
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

MODEL = "steered"
#: The word in a message of the person that names the part of a case.
PART = "use-case-part:"
#: The words with which this model tells its next run how far it came.
DONE = "steps done: "


def _text(message: dict[str, Any]) -> str:
    content = message.get("content") or ""
    if isinstance(content, str):
        return content
    return "".join(part.get("text", "") for part in content)


def _sent(arguments: str) -> dict[str, Any]:
    """The arguments of the one call in a program that this model wrote."""
    call = ast.parse(json.loads(arguments)["code"]).body[0].value.value
    return {one.arg: ast.literal_eval(one.value) for one in call.keywords}


def _program(verb: str, step: dict[str, Any]) -> dict[str, str]:
    """A program with one call; this file also runs alone, so it imports no other test."""
    given = ", ".join(f"{name}={value!r}" for name, value in step.items())
    code = f"await {verb}({given})"
    return {"name": "run_code", "arguments": json.dumps({"code": code})}


def _calls(messages: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The arguments of each call that was made, by the id of the call."""
    return {
        call["id"]: _sent(call["function"]["arguments"])
        for message in messages
        for call in message.get("tool_calls") or ()
    }


def _open_plan(told: str) -> str | None:
    """The plan of a call that still waits for a person."""
    # The question comes as a plan with the id of its approval, or as a refusal.
    waits = any(
        word in told
        for word in ("approval_id", "APPROVAL_REQUIRED", "CONFIRMATION_REQUIRED")
    )
    found = re.search(r'"plan_ref"\s*:\s*"([^"]+)"', told.replace('\\"', '"'))
    return found.group(1) if waits and found else None


def _told(messages: list[dict[str, Any]]) -> list[tuple[int, dict[str, Any], Any]]:
    """Where each answer of a tool stands, its call, and the plan that still waits."""
    made = _calls(messages)
    return [
        (at, made.get(each.get("tool_call_id", ""), {}), _open_plan(_text(each)))
        for at, each in enumerate(messages)
        if each.get("role") == "tool"
    ]


def _asked(order: dict[str, Any]) -> dict[str, Any]:
    """The arguments of the intent tool; an operation of arbora is asked for by its id."""
    if "op" in order:
        return order
    return {"op": "fleet.call", "params": order, "execute": True}


def _done_before(messages: list[dict[str, Any]]) -> int:
    """How many steps the earlier runs of this conversation did, as they said it."""
    said = " ".join(_text(m) for m in messages if m.get("role") == "assistant")
    return max(map(int, re.findall(re.escape(DONE) + r"(\d+)", said)), default=0)


def _approved(messages: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The approved call that arbora offers in the last answer and that nobody sent yet."""
    earlier = [_text(m) for m in messages if m.get("role") == "assistant" and _text(m)]
    sent = {call.get("plan_ref") for call in _calls(messages).values()}
    offered = re.findall(r"call act with (\{.*\})\. The plan", " \n".join(earlier[-1:]))
    calls = [json.loads(one) for one in offered]
    return next((call for call in calls if call["plan_ref"] not in sent), None)


def _leaves(value: Any) -> Iterator[str]:
    """The single values in an answer; JSON in a text is read as well."""
    if isinstance(value, str) and value[:1] in "{[":
        with contextlib.suppress(ValueError):
            value = json.loads(value)
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        for each in value:
            yield from _leaves(each)
    elif value is not None and not isinstance(value, bool):
        yield str(value)


def _heard(messages: list[dict[str, Any]]) -> str:
    """One sentence with the values of the systems, without what arbora adds to them."""
    found: dict[str, None] = {}
    for each in messages:
        if each.get("role") == "tool":
            with contextlib.suppress(ValueError):
                told = json.loads(_text(each))
                found |= dict.fromkeys(_leaves(told.get("result")))
    values = [value for value in found if not re.fullmatch(r"[0-9a-f]{32,}", value)]
    return f"The systems say: {'; '.join(values)}. " if values else ""


def _this_part(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The talk from the message on that names the present part of the case.

    One agent can have two parts, and its later run is told about the earlier part too.
    """
    named = [
        at
        for at, each in enumerate(messages)
        if each.get("role") == "user" and PART in _text(each)
    ]
    return messages[named[-1] :]


def _next(messages: list[dict[str, Any]], part: list[dict[str, Any]]) -> Any:
    """The next call as arguments of ``act``, or the text that ends this run."""
    told = _told(messages)
    done = _done_before(messages) + sum(plan is None for _, _, plan in told)
    if told and told[-1][2]:
        return f"{_heard(messages)}This call waits for your approval. {DONE}{done}"
    if approved := _approved(messages):
        return approved
    if done < len(part):
        return _asked(part[done])
    return f"{_heard(messages)}{DONE}{done}"


#: The line that tells the agent of a step what it has to do, and the results before it.
_STEP = re.compile(r"one step of a larger question: (.+)\.")
_RESULTS = "# Results of earlier steps"
#: The same heading as the harness writes it for the run that leads the case.
_OUTPUTS = "Dependency outputs (data):"


def _read_back(said: str) -> str:
    """What the earlier steps found; the run that leads a case has it in its message."""
    _, _, results = said.partition(_RESULTS if _RESULTS in said else _OUTPUTS)
    return f"The steps say: {results or said}"


def _part_of(said: str, named: list[str], cases: dict[str, Any]) -> Any:
    """The calls of this run: those of its step, or those of the part of its case."""
    step = _STEP.findall(said)
    key = f"{named[-1].partition('/')[0]}/step/{step[0]}" if step else named[-1]
    return cases.get(key, [])


#: Who says what the functions of a program are.
_FIRST = ("system", "developer")


def _can_call(request: dict[str, Any]) -> bool:
    """Whether the run was given the tool that all calls go through; a leading run is not."""
    return bool(request.get("tools")) and "async def act(" in _told_first(request)


def _told_first(request: dict[str, Any]) -> str:
    return "".join(_text(m) for m in request["messages"] if m["role"] in _FIRST)


def _does(
    request: dict[str, Any], said: str, named: list[str], cases: dict[str, Any]
) -> Any:
    """The next call of this run, or what it reads back when it has none."""
    part = _part_of(said, named, cases)
    if not _can_call(request) or (not part and _RESULTS in said):
        return _read_back(said)
    return _next(_this_part(request["messages"]), part)


def _answer(request: dict[str, Any], cases: dict[str, Any]) -> dict[str, Any]:
    messages = request["messages"]
    said = " ".join(_text(m) for m in messages if m.get("role") == "user")
    named = re.findall(re.escape(PART) + r"([\w/-]+)", said)
    step: Any = _does(request, said, named, cases) if named else "Nothing to do."
    if isinstance(step, str):
        return {"role": "assistant", "content": step}
    verb = step.pop("verb", "act")
    function = _program(verb, step)
    call = {"id": f"call-{len(messages)}", "type": "function", "function": function}
    return {"role": "assistant", "content": None, "tool_calls": [call]}


def _keep(request: dict[str, Any]) -> None:
    """Write the request down where ``USE_CASE_MODEL_LOG`` says, if it does."""
    if kept := os.environ.get("USE_CASE_MODEL_LOG"):
        with Path(kept).open("a") as log:
            log.write(json.dumps(request) + "\n")


class _Handler(http.server.BaseHTTPRequestHandler):
    orders = Path()

    def log_message(self, *_args: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        self._send("application/json", {"data": [{"id": MODEL, "object": "model"}]})

    def said(self, request: dict[str, Any]) -> dict[str, Any]:
        """The answer of the model to one request."""
        return _answer(request, json.loads(self.orders.read_text()))

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length") or 0)
        request = json.loads(self.rfile.read(length))
        _keep(request)
        said = self.said(request)
        ends = "tool_calls" if said.get("tool_calls") else "stop"
        head = {"id": "steered", "created": int(time.time()), "model": MODEL}
        usage = {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}
        if not request.get("stream"):
            choice = {"index": 0, "message": said, "finish_reason": ends}
            whole = {**head, "object": "chat.completion", "choices": [choice]}
            self._send("application/json", {**whole, "usage": usage})
            return
        for call in said.get("tool_calls") or ():
            call["index"] = 0
        head["object"] = "chat.completion.chunk"
        self._send(
            "text/event-stream",
            {**head, "choices": [{"index": 0, "delta": said, "finish_reason": None}]},
            {**head, "choices": [{"index": 0, "delta": {}, "finish_reason": ends}]},
            {**head, "choices": [], "usage": usage},
        )

    def _send(self, kind: str, *documents: dict[str, Any]) -> None:
        body = json.dumps(documents[0])
        if kind == "text/event-stream":
            lines = [*map(json.dumps, documents), "[DONE]"]
            body = "".join(f"data: {line}\n\n" for line in lines)
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body.encode())))
        self.end_headers()
        self.wfile.write(body.encode())


if __name__ == "__main__":
    _Handler.orders = Path(sys.argv[2])
    address = ("127.0.0.1", int(sys.argv[1]))
    http.server.ThreadingHTTPServer(address, _Handler).serve_forever()
