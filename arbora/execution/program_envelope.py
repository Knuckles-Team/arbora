"""The script the harness code step runs for one composed program.

ARBORA-PTE-R006. Arbora runs no program text: it wraps the caller's program
into one stdlib-only script and hands that to the harness code step, whose
sandbox runs it. The script defines ``call_tool`` and ``TOOLS``; ``call_tool`` reaches arbora only
through the run door (ARBORA-PTE-R007) with the run credential from the
allowlisted environment; runs the program body as an async function; captures
its printed lines as logs; and writes one JSON envelope -- the result, the
logs, or the error type and message -- as its only standard output.
"""

from __future__ import annotations

import json
import textwrap
from dataclasses import dataclass
from typing import Any

_PRELUDE = '''
import asyncio as _asyncio
import http.client as _http
import io as _io
import json as _json
import os as _os
import socket as _socket
import sys as _sys

_DOOR_SOCKET = _os.environ["ARBORA_DOOR_SOCKET"]
_CREDENTIAL = _os.environ["ARBORA_RUN_CREDENTIAL"]


class _DoorConnection(_http.HTTPConnection):
    """HTTP over the one door socket; the sandbox has no network."""

    def __init__(self):
        super().__init__("door")

    def connect(self):
        self.sock = _socket.socket(_socket.AF_UNIX, _socket.SOCK_STREAM)
        self.sock.connect(_DOOR_SOCKET)


class ToolCallRefused(Exception):
    """A governed refusal of one call: its closed code and detail."""

    def __init__(self, code, detail):
        super().__init__(code)
        self.code = code
        self.detail = detail


class ToolCallCapExceeded(ToolCallRefused):
    """The call past the run's tool-call cap; it never left the door."""


def _post(path, payload):
    body = _json.dumps(payload)
    connection = _DoorConnection()
    try:
        connection.request(
            "POST",
            path,
            body,
            {"Authorization": "Bearer " + _CREDENTIAL, "Content-Type": "application/json"},
        )
        return _json.loads(connection.getresponse().read())
    finally:
        connection.close()


def _answered(answer):
    if answer.get("ok"):
        return answer.get("result")
    code = answer.get("code")
    kind = ToolCallCapExceeded if code == "RESOURCE_LIMIT" else ToolCallRefused
    raise kind(code, answer.get("detail") or {})


async def call_tool(name, arguments=None):
    return _answered(_post("/call", {"tool": name, "arguments": dict(arguments or {})}))


async def find_tools(query, limit=10):
    """Search the caller's admitted catalog through the same door.

    Each match names its tool and whether this run may call it; finding a
    tool never adds it to the run's tools.
    """
    return _answered(_post("/find", {"query": query, "limit": limit}))


class _BoundTool:
    """One admitted tool: ``await tools[name].call(arguments)``."""

    def __init__(self, name):
        self.name = name

    async def call(self, arguments=None):
        return await call_tool(self.name, arguments)
'''

_EPILOGUE = """
_logs = _io.StringIO()
_stdout = _sys.stdout
_sys.stdout = _logs
try:
    _value = _asyncio.run(__arbora_program__())
    _envelope = {"status": "done", "result": _value}
except MemoryError:
    # The sandbox names a memory end itself; it is never the program's error.
    raise
except BaseException as _exc:
    _envelope = {"status": "error", "error_type": type(_exc).__name__, "message": str(_exc)}
finally:
    _sys.stdout = _stdout
_envelope["logs"] = _logs.getvalue().splitlines()
try:
    _text = _json.dumps(_envelope)
except (TypeError, ValueError):
    _text = _json.dumps(
        {
            "status": "error",
            "error_type": "ResultNotSerializable",
            "message": "the program result is not JSON",
            "logs": _envelope["logs"],
        }
    )
_stdout.write(_text)
"""


@dataclass(frozen=True, slots=True)
class ProgramEnvelope:
    """The program's answer as the script reported it."""

    status: str
    result: Any
    logs: tuple[str, ...]
    error_type: str
    message: str


def script_for(program: str, tool_names: tuple[str, ...]) -> str:
    """The whole script for one program: prelude, the program as a coroutine, epilogue.

    ``TOOLS`` names the admitted tools the program may call; it is the only
    surface it is told about, and the door refuses every other name.
    """
    body = textwrap.indent(program, "    ") if program.strip() else "    pass"
    return (
        _PRELUDE
        + f"\nTOOLS = tuple({json.dumps(list(tool_names))})\n"
        + "tools = {_name: _BoundTool(_name) for _name in TOOLS}\n"
        + "\n\nasync def __arbora_program__():\n"
        + body
        + "\n\n"
        + _EPILOGUE
    )


def read_envelope(text: str) -> ProgramEnvelope:
    """Parse the script's one JSON envelope; a malformed one is the program's failure."""
    try:
        data = json.loads(text)
    except ValueError:
        data = None
    if not isinstance(data, dict) or data.get("status") not in {"done", "error"}:
        return ProgramEnvelope("error", None, (), "MalformedEnvelope", "no envelope")
    logs = data.get("logs")
    return ProgramEnvelope(
        status=data["status"],
        result=data.get("result"),
        logs=tuple(str(line) for line in logs) if isinstance(logs, list) else (),
        error_type=str(data.get("error_type", "")),
        message=str(data.get("message", "")),
    )


__all__ = ["ProgramEnvelope", "read_envelope", "script_for"]
