"""A loopback OpenAI-compatible chat model for the real-boot test.

``python _boot_model.py <port>`` answers ``POST /v1/chat/completions`` with one
fixed assistant reply, plain or streamed (server-sent events), so an agent run
through the booted stack completes without a real model endpoint.
"""

from __future__ import annotations

import http.server
import json
import os
import re
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

REPLY = "Arbora boot reply: see https://example.org/arbora-boot for details."
MODEL = "boot-model"
MAX_ASTRAL_TRIGGER = "__arbora_test_max_astral_reply__"
OVERSIZED_EVENT_TRIGGER = "__arbora_test_oversized_terminal_event__"
#: A request with this text is answered only after a minute.
SLOW_REPLY_TRIGGER = "__arbora_test_slow_reply__"
#: The same, but only once a tool has answered in this run.
SLOW_AFTER_TOOL_TRIGGER = "__arbora_test_slow_after_tool__"
#: The JSON after this text is a tool call that the model makes once: ``{"tool", "with"}``.
#: Its reply then repeats what the tool answered.
TOOL_CALL_TRIGGER = "__arbora_test_tool_call__"
#: The JSON after this text says how a run goes: ``{"requests", "seconds"}``. Each request
#: takes so long, and each one before the last calls ``find``.
STEPS_TRIGGER = "__arbora_test_steps__"
#: The one tool of a run; every other tool is a function in its programs.
PROGRAM = "run_code"
_FUNCTION = re.compile(r"^async def (\w+)\(", re.MULTILINE)
MAX_ASTRAL_REPLY = "😀" * 65_536
OVERSIZED_EVENT_REPLY = "😀" * 100_000


def code_of(tool: str, arguments: Mapping[str, Any]) -> str:
    """A program with one call of ``tool``, whose answer is the answer of the program."""
    given = ", ".join(f"{name}={value!r}" for name, value in arguments.items())
    return f"await {tool}({given})"


def _in_a_program(tool: str, arguments: Mapping[str, Any]) -> dict[str, str]:
    code = code_of(tool, arguments)
    return {"name": PROGRAM, "arguments": json.dumps({"code": code})}


def _completion(reply: str = REPLY) -> dict:
    return {
        "id": "chatcmpl-boot",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": MODEL,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": reply},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


def _chunks(reply: str = REPLY) -> list[dict]:
    base = {
        "id": "chatcmpl-boot",
        "object": "chat.completion.chunk",
        "created": int(time.time()),
        "model": MODEL,
    }
    return [
        {
            **base,
            "choices": [
                {
                    "index": 0,
                    "delta": {"role": "assistant", "content": reply},
                    "finish_reason": None,
                }
            ],
        },
        {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]},
    ]


def _texts(messages: list[dict], role: str) -> list[str]:
    """What the messages of ``role`` say; a content can be one text or several parts."""
    said = [m.get("content") or "" for m in messages if m.get("role") == role]
    return [c if isinstance(c, str) else "".join(p["text"] for p in c) for c in said]


def _with_tools(request: dict) -> list[dict]:
    """The messages of a request that offers tools; one for a plan offers none."""
    return request.get("messages", []) if request.get("tools") else []


def _tool_call(messages: list[dict]) -> dict | None:
    """The call that a person's text orders, until a tool has answered."""
    asked = [t for t in _texts(messages, "user") if TOOL_CALL_TRIGGER in t]
    if not asked or _texts(messages, "tool"):
        return None
    order = json.loads(asked[-1].split(TOOL_CALL_TRIGGER, 1)[1])
    function = _in_a_program(order["tool"], order["with"])
    return {"index": 0, "id": "call-boot", "type": "function", "function": function}


def _steps(messages: list[dict]) -> dict:
    """What a person's text orders for every request of its run; empty for any other."""
    asked = [t for t in _texts(messages, "user") if STEPS_TRIGGER in t]
    return json.loads(asked[-1].split(STEPS_TRIGGER, 1)[1]) if asked else {}


def _next_step(messages: list[dict]) -> dict | None:
    """The search that a run in steps makes before its last request."""
    done = len(_texts(messages, "tool"))
    if done + 1 >= _steps(messages).get("requests", 0):
        return None
    function = _in_a_program("find", {"intent": f"step {done}"})
    return {
        "index": 0,
        "id": f"call-{done}",
        "type": "function",
        "function": function,
    }


def _call_of(messages: list[dict]) -> dict | None:
    """The tool call that belongs into the next answer, if any does."""
    return _tool_call(messages) or _next_step(messages)


def _record_times(request: dict, began: float) -> None:
    """Append when a request of a run in steps began and ended."""
    path, messages = os.getenv("BOOT_MODEL_REQUESTS"), request.get("messages", [])
    if not path or not _steps(messages):
        return
    row = {
        "user": _texts(messages, "user")[-1],
        "step": len(_texts(messages, "tool")),
        "began": began,
        "ended": time.time(),
    }
    with Path(path + ".times").open("a") as times:
        times.write(json.dumps(row) + "\n")


def _as_tool_call(answer: dict, call: dict) -> dict:
    """``answer`` with a tool call in the place of its text."""
    choice = answer["choices"][0]
    part = "delta" if "delta" in choice else "message"
    said = {"role": "assistant", "content": None, "tool_calls": [call]}
    ends = "tool_calls" if part == "message" else choice["finish_reason"]
    return {**answer, "choices": [{**choice, part: said, "finish_reason": ends}]}


def _ordered(request: dict, answers: list[dict]) -> list[dict]:
    """The answers, with a tool call when the request orders one."""
    call = _call_of(_with_tools(request))
    if call is None:
        return answers
    first = _as_tool_call(answers[0], call)
    rest = [
        json.loads(json.dumps(a).replace('"stop"', '"tool_calls"')) for a in answers[1:]
    ]
    return [first, *rest]


def _planned(request: dict) -> str | None:
    """A plan of one task, when the request asks for a plan and not for an answer."""
    messages = request.get("messages", [])
    told = [*_texts(messages, "system"), *_texts(messages, "developer")]
    if not any("output_task_id" in text for text in told):
        return None
    prompt = _texts(messages, "user")[-1]
    task = {"task_id": "answer", "prompt": prompt, "depends_on": []}
    return json.dumps({"tasks": [task], "output_task_id": "answer"})


def _told_by_tools(request: dict) -> str:
    messages = request.get("messages", [])
    if not any(TOOL_CALL_TRIGGER in text for text in _texts(messages, "user")):
        return ""
    return "".join(f" The tool said: {text}" for text in _texts(messages, "tool"))


def _reply(request: dict, messages: str) -> tuple[list[str], str]:
    """The proofs that the request names, and the text of the answer."""
    nonces = re.findall(r"proof-[0-9a-f]{32}", messages)
    # Only explicit synthetic test prompts select a large response.
    if MAX_ASTRAL_TRIGGER in messages:
        return nonces, MAX_ASTRAL_REPLY
    if OVERSIZED_EVENT_TRIGGER in messages:
        return nonces, OVERSIZED_EVENT_REPLY
    reply = REPLY + (" " + nonces[-1] if nonces else "")
    return nonces, _planned(request) or reply + _told_by_tools(request)


def _is_slow(request: dict, messages: str) -> bool:
    answered = _texts(request.get("messages", []), "tool")
    return SLOW_REPLY_TRIGGER in messages or (
        SLOW_AFTER_TOOL_TRIGGER in messages and bool(answered)
    )


def _told_first(messages: list[dict]) -> list[str]:
    return [*_texts(messages, "system"), *_texts(messages, "developer")]


def _record_request(request: dict) -> None:
    """Append what the model was given: the texts of each role and the tool names."""
    path = os.getenv("BOOT_MODEL_REQUESTS")
    if not path:
        return
    messages, offered = request.get("messages", []), request.get("tools", [])
    row = {
        "system": [
            m.get("content")
            for m in messages
            if m.get("role") in ("system", "developer")
        ],
        "user": [m.get("content") for m in messages if m.get("role") == "user"],
        "told": _texts(messages, "tool"),
        "tools": [t["function"]["name"] for t in offered],
        # What a program of this run can call.
        "functions": _FUNCTION.findall("\n".join(_told_first(messages))),
        "offered": offered,
        "at": time.time(),
        "settings": sorted(request.keys() - {"messages", "tools"}),
    }
    with Path(path).open("a") as requests:
        requests.write(json.dumps(row) + "\n")


class _Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, *_args: object) -> None:
        return

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        body = json.dumps(
            {"object": "list", "data": [{"id": MODEL, "object": "model"}]}
        ).encode()
        self._send(200, "application/json", body)

    def do_POST(self) -> None:  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length") or 0)
        request = json.loads(self.rfile.read(length) or b"{}")
        messages = json.dumps(request.get("messages", []))
        _record_request(request)
        began = time.time()
        time.sleep(60 * _is_slow(request, messages))
        time.sleep(_steps(request.get("messages", [])).get("seconds", 0))
        _record_times(request, began)
        nonces, reply = _reply(request, messages)
        if receipt_path := os.getenv("BOOT_MODEL_RECEIPTS"):
            with Path(receipt_path).open("a") as receipts:
                receipts.write(
                    json.dumps(
                        {"nonce": nonces[-1] if nonces else None, "reply": reply}
                    )
                    + "\n"
                )
        if not request.get("stream"):
            self._send(
                200,
                "application/json",
                json.dumps(_ordered(request, [_completion(reply)])[0]).encode(),
            )
            return
        frames = "".join(
            f"data: {json.dumps(chunk)}\n\n"
            for chunk in _ordered(request, _chunks(reply))
        )
        self._send(200, "text/event-stream", (frames + "data: [DONE]\n\n").encode())

    def _send(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    http.server.ThreadingHTTPServer(
        ("127.0.0.1", int(sys.argv[1])), _Handler
    ).serve_forever()
