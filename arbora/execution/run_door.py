"""The run door: one run's loopback endpoint and its run-scoped credential.

ARBORA-PTE-R007. For each composed run the door mints one credential on
behalf of the caller: the caller's admitted request is exchanged for an
opaque run credential, and no caller token ever reaches the script. The
credential is bound by construction to the one gate the handler built for
the run: the caller principal and tenant, the admitted tool set (operation
``fleet.call`` only) and the run's write list. Its audience is this
listener, which serves that run only. It expires at the run's wall time and
is revoked at disposal, when the listener closes and the value is dropped.

The script reaches the door through two allowlisted variables,
``ARBORA_RUN_DOOR`` and ``ARBORA_RUN_CREDENTIAL``. The value is never written
to disk, never placed in argv and never recorded. A request with a missing,
wrong, expired or revoked credential refuses ``UNAUTHENTICATED`` and reaches
nothing. The door also counts calls and refuses the call past the cap
``RESOURCE_LIMIT`` with no effect (ARBORA-PTE-R004).
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import secrets
import time
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

#: The script's two variables: where the door is and the run credential.
DOOR_VARIABLE = "ARBORA_RUN_DOOR"
CREDENTIAL_VARIABLE = "ARBORA_RUN_CREDENTIAL"

_HOST = "127.0.0.1"
_MAX_HEAD_BYTES = 16_384
_MAX_BODY_BYTES = 1_048_576

Gate = Callable[[str, dict[str, Any]], Awaitable[Mapping[str, Any]]]


class RunDoor:
    """One run's door endpoint; it admits only the credential it minted."""

    def __init__(
        self,
        gate: Gate,
        *,
        wall_time_ms: int,
        max_calls: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._gate = gate
        self._wall_time_ms = wall_time_ms
        self._max_calls = max_calls
        self._clock = clock
        self._credential: str | None = None
        self._expires_at = 0.0
        self._server: asyncio.Server | None = None
        self._port = 0
        self._calls = 0
        self._handlers: set[asyncio.Task[None]] = set()

    @property
    def port(self) -> int:
        """The listener's loopback port, the only one the sandbox may reach."""
        return self._port

    @property
    def host(self) -> str:
        return _HOST

    async def open(self) -> dict[str, str]:
        """Mint the credential, start the listener and answer the script's variables."""
        self._credential = secrets.token_urlsafe(32)
        self._expires_at = self._clock() + self._wall_time_ms / 1000
        self._server = await asyncio.start_server(self._serve, _HOST, 0)
        self._port = int(self._server.sockets[0].getsockname()[1])
        return {
            DOOR_VARIABLE: f"{_HOST}:{self._port}",
            CREDENTIAL_VARIABLE: self._credential,
        }

    async def close(self) -> None:
        """Revoke the credential, stop listening and settle every in-flight call."""
        self._credential = None
        server, self._server = self._server, None
        if server is not None:
            server.close()
        for task in list(self._handlers):
            task.cancel()
        for task in list(self._handlers):
            with contextlib.suppress(asyncio.CancelledError):
                await task
        if server is not None:
            await server.wait_closed()

    async def __aenter__(self) -> dict[str, str]:
        return await self.open()

    async def __aexit__(self, *_exc: object) -> None:
        await self.close()

    async def _serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._handlers.add(task)
        try:
            status, answer = await self._answer(reader)
            await _respond(writer, status, answer)
        except (
            ConnectionError,
            asyncio.IncompleteReadError,
            asyncio.LimitOverrunError,
            ValueError,
        ):
            pass
        finally:
            if task is not None:
                self._handlers.discard(task)
            writer.close()
            with contextlib.suppress(ConnectionError):
                await writer.wait_closed()

    async def _answer(
        self, reader: asyncio.StreamReader
    ) -> tuple[int, Mapping[str, Any]]:
        head = await reader.readuntil(b"\r\n\r\n")
        if len(head) > _MAX_HEAD_BYTES:
            return 431, _refused("INVALID_ARGUMENT")
        request_line, headers = _parse_head(head)
        if request_line != ("POST", "/call"):
            return 404, _refused("NOT_FOUND")
        if not self._admits(headers.get("authorization", "")):
            return 401, _refused("UNAUTHENTICATED")
        length = int(headers.get("content-length", "0"))
        if not 0 < length <= _MAX_BODY_BYTES:
            return 413, _refused("INVALID_ARGUMENT")
        body = json.loads(await reader.readexactly(length))
        if not isinstance(body, dict) or not isinstance(body.get("tool"), str):
            return 400, _refused("INVALID_ARGUMENT")
        arguments = body.get("arguments") or {}
        if not isinstance(arguments, dict):
            return 400, _refused("INVALID_ARGUMENT")
        self._calls += 1
        if self._calls > self._max_calls:
            return 200, _refused("RESOURCE_LIMIT", {"max_tool_calls": self._max_calls})
        return 200, await self._gate(body["tool"], arguments)

    def _admits(self, authorization: str) -> bool:
        """The minted credential, unexpired and unrevoked; nothing else."""
        credential = self._credential
        scheme, _, presented = authorization.partition(" ")
        if credential is None or scheme.lower() != "bearer" or not presented:
            return False
        if self._clock() >= self._expires_at:
            return False
        return hmac.compare_digest(presented.encode(), credential.encode())


def _refused(code: str, detail: Mapping[str, Any] | None = None) -> dict[str, Any]:
    return {"ok": False, "code": code, "detail": dict(detail or {})}


def _parse_head(head: bytes) -> tuple[tuple[str, str], dict[str, str]]:
    lines = head.decode("latin-1").split("\r\n")
    method, path, _version = lines[0].split(" ", 2)
    headers: dict[str, str] = {}
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if sep:
            headers[name.strip().lower()] = value.strip()
    return (method, path), headers


async def _respond(
    writer: asyncio.StreamWriter, status: int, answer: Mapping[str, Any]
) -> None:
    body = json.dumps(answer, default=str).encode()
    writer.write(
        f"HTTP/1.1 {status} X\r\ncontent-type: application/json\r\n"
        f"content-length: {len(body)}\r\nconnection: close\r\n\r\n".encode()
        + body
    )
    await writer.drain()


__all__ = ["CREDENTIAL_VARIABLE", "DOOR_VARIABLE", "Gate", "RunDoor"]
