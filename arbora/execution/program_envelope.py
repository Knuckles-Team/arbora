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
import sys as _sys

_DOOR_HOST, _, _DOOR_PORT = _os.environ["ARBORA_RUN_DOOR"].rpartition(":")
_CREDENTIAL = _os.environ["ARBORA_RUN_CREDENTIAL"]


class ToolCallRefused(Exception):
    """A governed refusal of one call: its closed code and detail."""

    def __init__(self, code, detail):
        super().__init__(code)
        self.code = code
        self.detail = detail


class ToolCallCapExceeded(ToolCallRefused):
    """The call past the run's tool-call cap; it never left the door."""


def _post(name, arguments):
    body = _json.dumps({"tool": name, "arguments": arguments})
    connection = _http.HTTPConnection(_DOOR_HOST, int(_DOOR_PORT))
    try:
        connection.request(
            "POST",
            "/call",
            body,
            {"Authorization": "Bearer " + _CREDENTIAL, "Content-Type": "application/json"},
        )
        return _json.loads(connection.getresponse().read())
    finally:
        connection.close()


async def call_tool(name, arguments=None):
    answer = _post(name, dict(arguments or {}))
    if answer.get("ok"):
        return answer.get("result")
    code = answer.get("code")
    kind = ToolCallCapExceeded if code == "RESOURCE_LIMIT" else ToolCallRefused
    raise kind(code, answer.get("detail") or {})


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
