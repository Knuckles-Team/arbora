"""Records that only arbora's own process reads and writes (ARBORA-IDENTITY-R055, R060).

They lie in the engine's key-value store, private to the identity of that process. Nobody
else can read or write them, whatever rights they hold.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping
from importlib import import_module
from typing import Any

__all__ = ["ANSWER_S", "AUDIT_S", "ProcessRecords", "append_event", "client_is_loaded"]

ANSWER_S = 2.0
#: An entry of the audit is on the disk of the engine before it answers, and a busy engine
#: puts many writes into one turn of the disk.
AUDIT_S = 5.0
_SCAN_PAGE = 1000


async def client_is_loaded() -> None:
    """Load the client's models before the time of an answer runs.

    The first call of a process loads them, and that takes seconds. A host command makes
    only a few calls, so its first one never came in time.
    """
    await asyncio.to_thread(import_module, "medulla.generated.models")


async def append_event(
    client: Any, op: str, status: str, request_id: str, evidence: Mapping[str, str]
) -> None:
    """One line of the identity audit; the claims of ``client`` are bound already."""
    text = json.dumps(dict(evidence), sort_keys=True)
    await client.admin.audit_append(
        op=op,
        surface="identity",
        params_sha256=hashlib.sha256(text.encode()).hexdigest(),
        status=status,
        request_id=request_id,
        audit_class="identity_chain",
        evidence=dict(evidence),
    )


class ProcessRecords:
    """The records of one namespace, read and written as arbora's process."""

    def __init__(
        self,
        namespace: str,
        connect: Callable[[], Awaitable[Any]],
        graph: str,
        process: Callable[[], Mapping[str, Any]],
    ) -> None:
        self._namespace, self._graph = namespace, graph
        self._connect, self._process = connect, process

    async def _send(self, send: Any, key: str, **more: Any) -> Any:
        return (await self._asked(send, key=key, **more)).payload

    async def _asked(self, send: Any, **more: Any) -> Any:
        from arbora.security.anonymous import client_scope

        where = {"namespace": self._namespace, "shared": False}
        await client_is_loaded()
        async with asyncio.timeout(ANSWER_S):
            client = await self._connect()
            with client_scope(client, dict(self._process())):
                return await send(client, {**where, **more}, self._graph)

    async def audit(
        self, op: str, status: str, request_id: str, evidence: Mapping[str, str]
    ) -> None:
        """Write one audit event as arbora's process, or raise."""
        from arbora.security.anonymous import client_scope

        await client_is_loaded()
        async with asyncio.timeout(AUDIT_S):
            client = await self._connect()
            with client_scope(client, dict(self._process())):
                await append_event(client, op, status, request_id, evidence)

    async def asker(self) -> tuple[Any, Mapping[str, Any]]:
        """The client and the claims of arbora's process, to ask the engine more."""
        return await self._connect(), dict(self._process())

    async def get(self, key: str) -> tuple[Any, int]:
        """The stored value and its version; ``None`` and 0 where there is none."""
        from medulla.generated.storage import send_kv_get

        entry = await self._send(send_kv_get, key)
        return (None, 0) if entry is None else (entry["value"], int(entry["version"]))

    async def scan(self, prefix: str) -> list[tuple[str, Any]]:
        """Every key that begins with ``prefix``, in order, with its value."""
        from medulla.generated.storage import decode_kv_scan, send_kv_scan

        found: list[tuple[str, Any]] = []
        where: dict[str, Any] = {"prefix": prefix, "limit": _SCAN_PAGE}
        while True:
            page = decode_kv_scan(await self._asked(send_kv_scan, **where))
            found += [(row.key, row.value) for row in page.entries]
            if not page.next_cursor:
                return found
            where["cursor"] = page.next_cursor

    async def put(self, key: str, version: int, new: bytes) -> bool:
        """Write ``new`` if the record still has ``version``; whether it was written."""
        from medulla.generated.storage import send_kv_cas

        done = await self._send(send_kv_cas, key, expected_version=version, new=new)
        return bool(done["swapped"])
