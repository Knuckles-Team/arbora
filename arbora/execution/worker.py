"""The worker child: one caller program over the host-admitted tools only.

Stdlib-only by construction (ARBORA-PTE-R006): the worker imports no arbora
module, the supervisor starts it with interpreter isolation under an empty
environment, and its stdout is the single channel the host reads -- every line
is one schema-validated JSON message. Program text sees only the admitted tool
surface the host bound for this run; secrets are never in this process, they
are injected host-side at call time by the gateway.

The bridge protocol is one JSON object per line in each direction. The host
writes the run bundle first, then one result per call request; the worker
writes call requests, captured program logs and exactly one terminal message
(``done`` or ``error``).
"""

from __future__ import annotations

import asyncio
import builtins
import json
import sys
import textwrap
import threading
from typing import Any

#: The only bundle protocol this worker speaks; a mismatch refuses to run.
PROTOCOL = 1

#: Builtins the program surface does not get. The withdrawal is friction for
#: naive filesystem/import attempts, not the security boundary -- the process
#: boundary is that boundary, and the isolation hardening slice owns the rest
#: (ARBORA-PTE-R006).
_WITHDRAWN_BUILTINS = frozenset(
    {
        "__import__",
        "open",
        "exec",
        "eval",
        "compile",
        "input",
        "breakpoint",
        "globals",
        "locals",
        "vars",
    }
)


class ToolCallRefused(Exception):
    """One in-program call the host refused; carries the closed code and detail."""

    def __init__(self, code: str, detail: Any = None) -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"tool call refused: {code}")


class ToolCallCapExceeded(Exception):
    """The program crossed the tool-call cap the host pinned (ARBORA-PTE-R004)."""


class _ProgramFailed(Exception):
    """The program's own failure, typed for the bridge report.

    The worker's blind catch re-raises as this typed failure; the bridge
    reports it as data, so a program's crash never crashes the worker.
    """

    def __init__(self, exc: BaseException) -> None:
        self.error_type = type(exc).__name__
        self.message = str(exc)[:1000]
        super().__init__(str(exc))


def _restricted_builtins() -> dict[str, Any]:
    """The program's builtin surface, minus the withdrawal set above."""
    return {
        name: value
        for name, value in vars(builtins).items()
        if name not in _WITHDRAWN_BUILTINS
    }


class _Bridge:
    """The one worker->host channel plus the host->worker response table."""

    def __init__(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}

    def emit(self, message: dict[str, Any]) -> None:
        """Write one protocol message; the host validates every line."""
        stream = sys.__stdout__
        if stream is None:
            raise RuntimeError("the worker process has no stdout")
        stream.write(json.dumps(message, ensure_ascii=False) + "\n")
        stream.flush()

    def log(self, stream: str, line: str) -> None:
        self.emit({"kind": "log", "stream": stream, "line": line})

    def deliver(self, message: dict[str, Any]) -> None:
        """Hand one host message to the call awaiting its ``call_id``."""
        call_id = message.get("call_id")
        if not isinstance(call_id, str):
            return
        future = self._pending.pop(call_id, None)
        if future is not None and not future.done():
            self._loop.call_soon_threadsafe(future.set_result, message)

    def wait_response(self, call_id: str) -> asyncio.Future[dict[str, Any]]:
        future: asyncio.Future[dict[str, Any]] = self._loop.create_future()
        self._pending[call_id] = future
        return future


class _LogCapture:
    """A file-like that turns program writes into log messages on the bridge.

    The program's ``print`` and stderr never touch a terminal or a file: each
    complete line leaves as one ``log`` message, so the validated channel
    stays parseable no matter what the program prints.
    """

    def __init__(self, bridge: _Bridge, stream: str) -> None:
        self._bridge = bridge
        self._stream = stream
        self._pending = ""

    def write(self, text: str) -> int:
        if not text:
            return 0
        self._pending += text
        while "\n" in self._pending:
            line, self._pending = self._pending.split("\n", 1)
            self._bridge.log(self._stream, line)
        return len(text)

    def flush(self) -> None:
        if self._pending:
            self._bridge.log(self._stream, self._pending)
            self._pending = ""

    def writable(self) -> bool:
        return True

    def isatty(self) -> bool:
        return False

    @property
    def encoding(self) -> str:
        return "utf-8"


class _BoundTool:
    """One admitted tool, callable over the bridge: ``await tools[name].call(args)``."""

    def __init__(self, tools: _Tools, name: str) -> None:
        self._tools = tools
        self._name = name

    @property
    def name(self) -> str:
        return self._name

    async def call(self, arguments: dict[str, Any] | None = None) -> Any:
        return await self._tools.call_tool(self._name, arguments or {})


class _Tools:
    """The admitted tool surface: host-bound names, callable over the bridge.

    Only the names the host admitted for this run are bound. A call leaves as
    a bridge request carrying the admitted name and the arguments; the host
    resolves the name through its invoke-time admitted table and rechecks
    item authority at call time, so a program-supplied string never reaches a
    transport (ARBORA-PTE-R002/R003).
    """

    def __init__(self, bridge: _Bridge, names: tuple[str, ...], cap: int) -> None:
        self._bridge = bridge
        self._names = names
        self._cap = cap
        self._calls = 0
        self._bound = {name: _BoundTool(self, name) for name in names}

    @property
    def bound(self) -> dict[str, Any]:
        return self._bound

    @property
    def names(self) -> tuple[str, ...]:
        return self._names

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        if name not in self._bound:
            raise ToolCallRefused("UNKNOWN_TOOL", {"tool": name})
        self._calls += 1
        if self._calls > self._cap:
            raise ToolCallCapExceeded(f"tool call cap {self._cap} reached")
        call_id = f"t{self._calls}"
        future = self._bridge.wait_response(call_id)
        self._bridge.emit(
            {
                "kind": "call",
                "call_id": call_id,
                "tool": name,
                "arguments": arguments,
            }
        )
        response = await future
        if not response.get("ok"):
            raise ToolCallRefused(
                str(response.get("code", "POLICY_DENIED")), response.get("detail")
            )
        return response.get("result")


async def _execute(program: str, tools: _Tools) -> Any:
    """Run the program text as the body of one coroutine; ``return`` and
    top-level ``await`` are the program's surface."""
    body = textwrap.indent(program, "    ")
    if not body.strip():
        body = "    pass\n"
    elif not body.endswith("\n"):
        body += "\n"
    namespace: dict[str, Any] = {
        "__builtins__": _restricted_builtins(),
        "tools": tools.bound,
        "call_tool": tools.call_tool,
        "TOOLS": tools.names,
    }
    # The program text IS the payload: it runs only inside this dedicated,
    # isolated child process (ARBORA-PTE-R006); the host never execs it.
    compiled = compile(f"async def _entry():\n{body}", "<program>", "exec")
    exec(compiled, namespace)  # nosec B102 - caller program text, confined to this isolated child
    return await namespace["_entry"]()


def _read_host(bridge: _Bridge) -> None:
    """The host->worker reader: one thread, dispatching results by call id."""
    while True:
        line = sys.stdin.readline()
        if not line:
            return
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if isinstance(message, dict):
            bridge.deliver(message)


async def _run_guarded(program: str, tools: _Tools) -> Any:
    """The program runs; its own failure leaves as typed data, never a crash."""
    try:
        return await _execute(program, tools)
    except (ToolCallRefused, ToolCallCapExceeded):
        raise
    except Exception as exc:
        raise _ProgramFailed(exc) from exc


async def _run(bundle: dict[str, Any]) -> int:
    loop = asyncio.get_running_loop()
    bridge = _Bridge(loop)
    threading.Thread(target=_read_host, args=(bridge,), daemon=True).start()
    capture_out = _LogCapture(bridge, "stdout")
    capture_err = _LogCapture(bridge, "stderr")
    saved_out, saved_err = sys.stdout, sys.stderr
    sys.stdout, sys.stderr = capture_out, capture_err
    try:
        tools = _Tools(
            bridge, tuple(bundle["tool_names"]), int(bundle["max_tool_calls"])
        )
        value = await _run_guarded(str(bundle["program"]), tools)
    except ToolCallCapExceeded as exc:
        _emit_error(bridge, "ToolCallCapExceeded", str(exc))
        return 1
    except ToolCallRefused as exc:
        _emit_error(
            bridge,
            "ToolCallRefused",
            json.dumps({"code": exc.code, "detail": exc.detail}, default=str),
        )
        return 1
    except _ProgramFailed as failed:
        _emit_error(bridge, failed.error_type, failed.message)
        return 1
    finally:
        sys.stdout, sys.stderr = saved_out, saved_err
        capture_out.flush()
        capture_err.flush()
    try:
        bridge.emit({"kind": "done", "result": value})
    except TypeError:
        _emit_error(
            bridge,
            "ResultNotSerializable",
            "the program result is not JSON-serializable",
        )
        return 1
    return 0


def _emit_error(bridge: _Bridge, error_type: str, message: str) -> None:
    bridge.emit(
        {"kind": "error", "error_type": error_type[:128], "message": message[:2048]}
    )


def _valid_bundle(bundle: Any) -> bool:
    return (
        isinstance(bundle, dict)
        and bundle.get("protocol") == PROTOCOL
        and isinstance(bundle.get("program"), str)
        and isinstance(bundle.get("tool_names"), list)
        and isinstance(bundle.get("max_tool_calls"), int)
        and not isinstance(bundle.get("max_tool_calls"), bool)
    )


def main() -> int:
    """The child entry: read the run bundle, run it, exit with its outcome."""
    line = sys.stdin.readline()
    if not line:
        return 2
    try:
        bundle = json.loads(line)
    except ValueError:
        return 2
    if not _valid_bundle(bundle):
        return 2
    return asyncio.run(_run(bundle))


if __name__ == "__main__":
    sys.exit(main())
