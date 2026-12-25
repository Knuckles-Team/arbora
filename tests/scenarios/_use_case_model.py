"""A steered model for the use cases: ``python _use_case_model.py <port> <cases.json>``.

It makes the calls that the message of the person orders, one after the other, and then
repeats what the tools told it. It proves the way from the person to the systems and back.
It proves nothing about how well an agent works: only a real model does that.
"""

from __future__ import annotations

import http.server
import json
import os
import re
import sys
import time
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


def _calls(messages: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The arguments of each call that was made, by the id of the call."""
    return {
        call["id"]: json.loads(call["function"]["arguments"])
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


def _next(messages: list[dict[str, Any]], part: list[dict[str, Any]]) -> Any:
    """The next call as arguments of ``act``, or the text that ends this run."""
    told = _told(messages)
    done = _done_before(messages) + sum(plan is None for _, _, plan in told)
    if told and told[-1][2]:
        return f"This call waits for your approval. {DONE}{done}"
    if approved := _approved(messages):
        return approved
    if done < len(part):
        return _asked(part[done])
    heard = " ".join(_text(m) for m in messages if m.get("role") == "tool")
    return f"{heard} {DONE}{done}"


def _answer(request: dict[str, Any], cases: dict[str, Any]) -> dict[str, Any]:
    messages = request["messages"]
    said = " ".join(_text(m) for m in messages if m.get("role") == "user")
    named = re.findall(re.escape(PART) + r"([\w/-]+)", said)
    step: Any = "Nothing to do."
    if named and request.get("tools"):
        step = _next(messages, cases[named[-1]])
    if isinstance(step, str):
        return {"role": "assistant", "content": step}
    verb = step.pop("verb", "act")
    function = {"name": verb, "arguments": json.dumps(step)}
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

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length") or 0)
        request = json.loads(self.rfile.read(length))
        _keep(request)
        said = _answer(request, json.loads(self.orders.read_text()))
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
