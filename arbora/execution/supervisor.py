"""Host-side supervision of one composed-execution worker run.

The resource and isolation boundaries live here (ARBORA-PTE-R004/R006): one
dedicated interpreter per run, started isolated (``-I -S``) under an empty
environment so no credential is visible to program text, a fresh temporary
working directory, and stdout as the only channel -- every line the worker
writes is schema-validated by the models below. Wall-clock expiry terminates
the worker's process group, settles the exchange and reaps the process; a
missing or unspawnable runtime refuses through :class:`WorkerUnavailable` and
no degraded path runs program text.

The supervisor holds no authority: every tool call leaves through the
``on_call`` the host operation supplies, which re-resolves the call through
the fleet gateway exactly as a direct call is governed.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import signal
import sys
import tempfile
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from types import MappingProxyType
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from arbora.execution import worker as _worker

#: One bridge line cannot exceed this; a longer line is a protocol violation.
MAX_LINE_BYTES = 1 << 20

#: The host-side ceiling of the tool-call cap (ARBORA-PTE-R004, slice one).
MAX_TOOL_CALLS = 64

#: Grace between the termination signal and the kill; then the group dies.
_TERMINATE_GRACE_S = 1.0

#: The callback the host operation supplies: one in-program call in, the
#: bridge response out (``{"ok": bool, ...}``).
OnCall = Callable[[str, Mapping[str, Any]], Awaitable[Mapping[str, Any]]]


class WorkerFailure(Exception):
    """The run could not complete; the handler maps it to a closed code."""


class WorkerUnavailable(WorkerFailure):
    """The worker runtime is missing or unspawnable (ARBORA-PTE-R006)."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(reason)


class WorkerTimeout(WorkerFailure):
    """The wall clock expired; the worker was terminated and reaped (R004)."""

    def __init__(self, timeout_ms: int, returncode: int | None) -> None:
        self.timeout_ms = timeout_ms
        self.returncode = returncode
        super().__init__(f"run exceeded {timeout_ms} ms")


class WorkerCrashed(WorkerFailure):
    """The worker died or broke the protocol; an internal failure (R004)."""

    def __init__(self, reason: str, returncode: int | None = None) -> None:
        self.reason = reason
        self.returncode = returncode
        super().__init__(reason)


class WorkerCall(BaseModel):
    """One tool call the program requested over the bridge."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["call"]
    call_id: str = Field(min_length=1, max_length=32)
    tool: str = Field(min_length=1, max_length=512)
    arguments: dict[str, Any] = Field(default_factory=dict)


class WorkerLog(BaseModel):
    """One captured program output line; the program never touches a fd."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["log"]
    stream: Literal["stdout", "stderr"]
    line: str = Field(max_length=65_536)


class WorkerDone(BaseModel):
    """The program completed; ``result`` is its JSON value."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["done"]
    result: Any = None


class WorkerError(BaseModel):
    """The program or the worker ended the run with a typed error."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["error"]
    error_type: str = Field(min_length=1, max_length=128)
    message: str = Field(default="", max_length=2048)


_MESSAGE_MODELS: Mapping[str, type[BaseModel]] = MappingProxyType(
    {
        "call": WorkerCall,
        "log": WorkerLog,
        "done": WorkerDone,
        "error": WorkerError,
    }
)


@dataclass(frozen=True, slots=True)
class WorkerOutcome:
    """A run that reached its terminal message; failures raise instead."""

    status: Literal["done", "error"]
    result: Any = None
    error_type: str = ""
    message: str = ""
    logs: tuple[str, ...] = ()
    returncode: int | None = None


@dataclass
class _Exchange:
    """Mutable state of one exchange: the captured log lines and the count."""

    logs: list[str] = field(default_factory=list)
    calls: int = 0


def worker_environment() -> dict[str, str]:
    """The worker's environment: empty on purpose (ARBORA-PTE-R006).

    No credential, no profile, no path: program text and the worker see
    nothing the host did not put on the bridge. A later slice that needs one
    safe variable adds it here and nowhere else.
    """
    return {}


def _parse_message(raw: bytes) -> BaseModel:
    """Validate one worker line; anything else is a protocol violation."""
    try:
        payload = json.loads(raw)
    except (ValueError, UnicodeDecodeError) as exc:
        raise WorkerCrashed("the worker wrote a non-JSON line") from exc
    if not isinstance(payload, dict):
        raise WorkerCrashed("the worker wrote a non-object line")
    model = _MESSAGE_MODELS.get(str(payload.get("kind")))
    if model is None:
        raise WorkerCrashed("the worker wrote an unknown message kind")
    try:
        return model.model_validate(payload)
    except ValidationError as exc:
        raise WorkerCrashed("the worker wrote an invalid message") from exc


def _signal_group(proc: asyncio.subprocess.Process, sig: signal.Signals) -> None:
    """Signal the worker's whole process group; it owns the group."""
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError):
        with contextlib.suppress(ProcessLookupError):
            proc.send_signal(sig)


def _bundle_line(program: str, tool_names: tuple[str, ...], cap: int) -> bytes:
    """The run bundle: protocol, program text, admitted names, the cap."""
    return (
        json.dumps(
            {
                "protocol": _worker.PROTOCOL,
                "program": program,
                "tool_names": list(tool_names),
                "max_tool_calls": cap,
            }
        ).encode()
        + b"\n"
    )


async def _next_message(
    stdout: asyncio.StreamReader, proc: asyncio.subprocess.Process
) -> BaseModel:
    """One validated worker message; EOF, size and shape break the protocol."""
    line = await stdout.readline()
    if not line:
        returncode = await proc.wait()
        raise WorkerCrashed("the worker exited before it answered", returncode)
    if len(line) > MAX_LINE_BYTES:
        raise WorkerCrashed("the worker wrote an oversized line")
    return _parse_message(line)


def _log_line(message: WorkerLog) -> str:
    """One captured log line as it rides the result."""
    return message.line if message.stream == "stdout" else f"stderr: {message.line}"


async def _answer_call(
    message: WorkerCall,
    stdin: asyncio.StreamWriter,
    exchange: _Exchange,
    cap: int,
    on_call: OnCall,
) -> None:
    """Govern one in-program call through ``on_call`` and answer the worker."""
    exchange.calls += 1
    if exchange.calls > cap:
        raise WorkerCrashed("the worker exceeded the tool-call cap")
    response = await on_call(message.tool, message.arguments)
    reply = {"kind": "result", "call_id": message.call_id, **response}
    stdin.write(json.dumps(reply).encode() + b"\n")
    await stdin.drain()


async def _dispatch(
    message: BaseModel,
    stdin: asyncio.StreamWriter,
    exchange: _Exchange,
    cap: int,
    on_call: OnCall,
) -> WorkerOutcome | None:
    """One message in: answer it, record its log, or end the exchange."""
    if isinstance(message, WorkerCall):
        await _answer_call(message, stdin, exchange, cap, on_call)
        return None
    if isinstance(message, WorkerLog):
        exchange.logs.append(_log_line(message))
        return None
    if isinstance(message, WorkerDone):
        return WorkerOutcome(
            status="done", result=message.result, logs=tuple(exchange.logs)
        )
    if isinstance(message, WorkerError):
        return WorkerOutcome(
            status="error",
            error_type=message.error_type,
            message=message.message,
            logs=tuple(exchange.logs),
        )
    raise WorkerCrashed("the worker wrote an unusable message")


class WorkerSupervisor:
    """One dedicated worker process per run; nothing runs without one."""

    def __init__(self, *, interpreter: str | None = None) -> None:
        self._interpreter = interpreter or sys.executable

    async def run(
        self,
        *,
        program: str,
        tool_names: tuple[str, ...],
        max_tool_calls: int,
        timeout_ms: int,
        on_call: OnCall,
    ) -> WorkerOutcome:
        """Run one program; raise on timeout, crash or missing runtime."""
        cap = min(max_tool_calls, MAX_TOOL_CALLS)
        workdir = tempfile.mkdtemp(prefix="arbora-exec-")
        try:
            proc = await self._spawn(workdir)
        except WorkerUnavailable:
            shutil.rmtree(workdir, ignore_errors=True)
            raise
        try:
            async with asyncio.timeout(timeout_ms / 1000):
                outcome = await self._exchange(proc, program, tool_names, cap, on_call)
            await self._settle(proc)
            return replace(outcome, returncode=proc.returncode)
        except TimeoutError as exc:
            await self._settle(proc)
            raise WorkerTimeout(timeout_ms, proc.returncode) from exc
        except WorkerCrashed as exc:
            await self._settle(proc)
            raise WorkerCrashed(exc.reason, proc.returncode) from exc
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    async def _spawn(self, workdir: str) -> asyncio.subprocess.Process:
        """Start the isolated child; a missing runtime refuses, never degrades."""
        try:
            return await asyncio.create_subprocess_exec(
                self._interpreter,
                "-I",
                "-S",
                "-X",
                "utf8",
                str(Path(_worker.__file__)),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
                cwd=workdir,
                env=worker_environment(),
                start_new_session=True,
            )
        except (OSError, ValueError) as exc:
            raise WorkerUnavailable(
                f"the execution runtime is not available: {exc}"
            ) from exc

    async def _exchange(
        self,
        proc: asyncio.subprocess.Process,
        program: str,
        tool_names: tuple[str, ...],
        cap: int,
        on_call: OnCall,
    ) -> WorkerOutcome:
        """One bundle in, validated messages out, governed calls through ``on_call``."""
        stdin, stdout = proc.stdin, proc.stdout
        if stdin is None or stdout is None:
            raise WorkerCrashed("the worker was spawned without its streams")
        stdin.write(_bundle_line(program, tool_names, cap))
        await stdin.drain()
        exchange = _Exchange()
        while True:
            message = await _next_message(stdout, proc)
            outcome = await _dispatch(message, stdin, exchange, cap, on_call)
            if outcome is not None:
                return outcome

    async def _settle(self, proc: asyncio.subprocess.Process) -> None:
        """Terminate, grace, kill and reap: no worker outlives its run (R004).

        Every in-flight bridge call has already settled with the cancelled
        exchange; this settles the process itself.
        """
        if proc.returncode is None:
            _signal_group(proc, signal.SIGTERM)
            try:
                await asyncio.wait_for(proc.wait(), _TERMINATE_GRACE_S)
            except TimeoutError:
                _signal_group(proc, signal.SIGKILL)
                await proc.wait()
        if proc.stdin is not None:
            proc.stdin.close()


__all__ = [
    "MAX_LINE_BYTES",
    "MAX_TOOL_CALLS",
    "OnCall",
    "WorkerCrashed",
    "WorkerDone",
    "WorkerError",
    "WorkerFailure",
    "WorkerLog",
    "WorkerOutcome",
    "WorkerSupervisor",
    "WorkerTimeout",
    "WorkerUnavailable",
    "worker_environment",
]
