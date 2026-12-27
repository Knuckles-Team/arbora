"""A model that does what the message of the person orders, for the coding door.

``person("fix it", step("read_file", path="a.py"))`` is a message; the model makes its steps one after the
other and then says what it was told. It proves the way between the person, arbora and the
folder. It proves nothing about how well a model codes.
"""

from __future__ import annotations

import http.server
import json
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from tests import program_calls
from tests.scenarios import _use_case_model as steered

_ORDER = "@steps "


def step(tool: str, **args: Any) -> dict[str, Any]:
    return {"tool": tool, "args": args}


def person(text: str, *steps: dict[str, Any]) -> str:
    return f"{text}\n{_ORDER}{json.dumps(steps)}"


def _turn(messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
    """The last message of the person, and what came after it."""
    last = max(at for at, one in enumerate(messages) if one["role"] == "user")
    return steered._text(messages[last]), messages[last + 1 :]


class CoderModel(steered._Handler):
    """Notes every request, and can be held before its last answer."""

    seen: list[dict[str, Any]]
    held: threading.Event
    #: Cleared to let the model think for a while before each of its steps.
    thinks: threading.Event

    def said(self, request: dict[str, Any]) -> dict[str, Any]:
        self.seen.append(request)
        asked, after = _turn(request["messages"])
        steps = json.loads(asked.partition(_ORDER)[2].partition("\n")[0] or "[]")
        done = [one for one in after if one["role"] == "tool"]
        self.thinks.wait(60)
        if len(done) < len(steps):
            order = steps[len(done)]
            function = program_calls.function(order["tool"], order["args"])
            name = f"call-{len(request['messages'])}"
            call = {"id": name, "type": "function", "function": function}
            words = f"Now {order['tool']}. "
            return {"role": "assistant", "content": words, "tool_calls": [call]}
        self.held.wait(60)
        told = " | ".join(steered._text(one) for one in done)
        return {"role": "assistant", "content": f"Done. {told}"}


@contextmanager
def coder_model(port: int) -> Iterator[type[CoderModel]]:
    model: type[CoderModel] = type(
        "Model",
        (CoderModel,),
        {
            "seen": [],
            "held": threading.Event(),
            "thinks": threading.Event(),
        },
    )
    model.held.set()
    model.thinks.set()
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), model)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield model
    finally:
        model.held.set()
        server.shutdown()
        server.server_close()
