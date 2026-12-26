"""The run door: one run's Unix socket and its run-scoped credential.

ARBORA-PTE-R007. The door issues one credential per run, after the invoke
pipeline has verified the caller's own token: an opaque random value held
server-side for the run only, and the caller's token never reaches the
script. The credential is bound by construction to the one gate the handler
built for the run: the caller principal and tenant, the run, the admitted
tool set (operation ``fleet.call`` only) and the run's write list. Its
audience is this door, a Unix socket in a private directory that serves that
run only and that the code step bind-mounts into its sandbox, which has no
network (ARBORA-PTE-R006). It expires at the run's wall time and is revoked
at disposal, when the socket closes and the value is dropped.

The script reaches the door at the socket the sandbox names in
``ARBORA_DOOR_SOCKET`` with the credential in ``ARBORA_RUN_CREDENTIAL``. The
value is never written to disk, never placed in argv and never recorded. A request with a missing,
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
import shutil
import time
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

from arbora.core.answer_json import answer_default
from arbora.core.socket_folder import socket_folder

#: The script's variable carrying the run credential; the sandbox names the
#: door socket itself.
CREDENTIAL_VARIABLE = "ARBORA_RUN_CREDENTIAL"

_SOCKET_NAME = "door.sock"
_MAX_HEAD_BYTES = 16_384
_MAX_BODY_BYTES = 1_048_576

Gate = Callable[[str, dict[str, Any]], Awaitable[Mapping[str, Any]]]
#: The run's find: a query and a result bound, answered over the caller's
#: admitted catalog (ARBORA-PTE-R009).
Finder = Callable[[str, int], Awaitable[Mapping[str, Any]]]

_MAX_FIND_LIMIT = 50


class RunDoor:
    """One run's door endpoint; it admits only the credential it minted."""

    def __init__(
        self,
        gate: Gate,
        *,
        finder: Finder | None = None,
        wall_time_ms: int,
        launch_ms: int,
        max_calls: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._gate = gate
        self._finder = finder
        self._wall_time_ms = wall_time_ms
        self._launch_ms = launch_ms
        self._max_calls = max_calls
        self._clock = clock
        self._credential: str | None = None
        self._expires_at: float | None = None
        self._cap_at = 0.0
        self._server: asyncio.Server | None = None
        self._directory: Path | None = None
        self._calls = 0
        self._handlers: set[asyncio.Task[None]] = set()

    @property
    def socket_path(self) -> Path:
        """The run's door socket on the host, the one path the sandbox mounts."""
        if self._directory is None:
            raise RuntimeError("the run door is not open")
        return self._directory / _SOCKET_NAME

    async def open(self) -> dict[str, str]:
        """Issue the credential, start the socket and answer the script's variable."""
        self._credential = secrets.token_urlsafe(32)
        self._expires_at = None
        self._cap_at = self._clock() + (self._launch_ms + self._wall_time_ms) / 1000
        self._directory = socket_folder("arbora-run-door-", _SOCKET_NAME)
        self._server = await asyncio.start_unix_server(
            self._serve, path=str(self.socket_path)
        )
        return {CREDENTIAL_VARIABLE: self._credential}

    async def close(self) -> None:
        """Revoke the credential, stop serving and settle every in-flight call."""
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
        self._remove_socket_directory()

    def _remove_socket_directory(self) -> None:
        directory, self._directory = self._directory, None
        if directory is not None:
            shutil.rmtree(directory, ignore_errors=True)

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
        if request_line not in {("POST", "/call"), ("POST", "/find")}:
            return 404, _refused("NOT_FOUND")
        if not self._admits(headers.get("authorization", "")):
            return 401, _refused("UNAUTHENTICATED")
        length = int(headers.get("content-length", "0"))
        if not 0 < length <= _MAX_BODY_BYTES:
            return 413, _refused("INVALID_ARGUMENT")
        body = json.loads(await reader.readexactly(length))
        if not isinstance(body, dict):
            return 400, _refused("INVALID_ARGUMENT")
        if request_line[1] == "/find":
            return await self._find(body)
        return await self._call(body)

    def _counted(self) -> dict[str, Any] | None:
        """Count one door request; past the cap it refuses with no effect (R004)."""
        self._calls += 1
        if self._calls > self._max_calls:
            return _refused("RESOURCE_LIMIT", {"max_tool_calls": self._max_calls})
        return None

    async def _call(self, body: Mapping[str, Any]) -> tuple[int, Mapping[str, Any]]:
        arguments = body.get("arguments") or {}
        if not isinstance(body.get("tool"), str) or not isinstance(arguments, dict):
            return 400, _refused("INVALID_ARGUMENT")
        over = self._counted()
        if over is not None:
            return 200, over
        return 200, await self._gate(body["tool"], arguments)

    async def _find(self, body: Mapping[str, Any]) -> tuple[int, Mapping[str, Any]]:
        query, limit = body.get("query"), body.get("limit", 10)
        if (
            not isinstance(query, str)
            or not query.strip()
            or isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= _MAX_FIND_LIMIT
        ):
            return 400, _refused("INVALID_ARGUMENT")
        if self._finder is None:
            return 404, _refused("NOT_FOUND")
        over = self._counted()
        if over is not None:
            return 200, over
        return 200, await self._finder(query, limit)

    def _admits(self, authorization: str) -> bool:
        """The issued credential, unexpired and unrevoked; nothing else.

        The run's wall time counts from the credential's first use, which is
        inside the sandbox's own wall clock, so a slow sandbox launch never
        expires it early; an absolute cap from issuance bounds it either way,
        and disposal revokes it whatever the clock says.
        """
        credential = self._credential
        scheme, _, presented = authorization.partition(" ")
        if credential is None or scheme.lower() != "bearer" or not presented:
            return False
        if not hmac.compare_digest(presented.encode(), credential.encode()):
            return False
        return self._unexpired()

    def _unexpired(self) -> bool:
        """The wall time from the first use, never past the cap from issuance.

        The cap is the code step's launch bound plus the run's wall time, so a
        credential is never valid past it even if it is never used or its
        disposal is missed.
        """
        now = self._clock()
        if self._expires_at is None:
            self._expires_at = now + self._wall_time_ms / 1000
        return now < min(self._expires_at, self._cap_at)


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
    body = json.dumps(answer, default=answer_default).encode()
    writer.write(
        f"HTTP/1.1 {status} X\r\ncontent-type: application/json\r\n"
        f"content-length: {len(body)}\r\nconnection: close\r\n\r\n".encode()
        + body
    )
    await writer.drain()


__all__ = ["CREDENTIAL_VARIABLE", "Finder", "Gate", "RunDoor"]
