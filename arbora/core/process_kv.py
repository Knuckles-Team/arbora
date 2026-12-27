"""Versioned JSON records that arbora's process keeps in the engine.

The engine keeps a record private to its writer. Arbora's process writes and reads all of
them, under the tenant of the verified caller, so no caller can change one by a call of the
engine.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import AsyncIterator, Callable, Mapping
from typing import Any

from arbora.core.all_pages import all_pages

__all__ = ["ProcessKv"]


class ProcessKv:
    """The records of one constant namespace over the engine's ``KvGet`` and ``KvCas``."""

    def __init__(self, engine_provider: Callable[[], Any], namespace: str) -> None:
        self._engine_provider, self._namespace = engine_provider, namespace

    async def _send(
        self, method: str, params: dict[str, Any], key: str | None = None
    ) -> Any:
        engine = self._engine_provider()
        if engine is None:
            raise RuntimeError(f"the store of {self._namespace} is unavailable")
        routed = getattr(
            engine, "process_session_client", getattr(engine, "_session_client", None)
        )
        client = routed() if callable(routed) else engine
        result = await client._send(method, params, None, idempotency_key=key)
        return getattr(result, "payload", result)

    async def get(self, key: str) -> tuple[dict[str, Any], int] | None:
        entry = await self._send(
            "KvGet", {"namespace": self._namespace, "key": key, "shared": False}
        )
        if not isinstance(entry, Mapping) or "value" not in entry:
            return None
        value = json.loads(bytes(entry["value"]))
        return value, int(entry.get("version", 0))

    async def cas(
        self, key: str, expected_version: int, record: dict[str, Any]
    ) -> bool:
        return await self.swap(key, expected_version, record) is not None

    async def swap(
        self, key: str, expected_version: int, record: dict[str, Any]
    ) -> int | None:
        """The version that ``record`` got, or ``None`` when another one stands there."""
        raw = json.dumps(record, sort_keys=True, separators=(",", ":")).encode()
        receipt = await self._send(
            "KvCas",
            {
                "namespace": self._namespace,
                "key": key,
                "shared": False,
                "expected_version": expected_version,
                "new": raw,
            },
            self._write_key(key, expected_version, raw),
        )
        if not isinstance(receipt, Mapping) or not receipt.get("swapped"):
            return None
        return int(receipt["version"])

    async def _page(self, prefix: str, limit: int, cursor: str | None = None) -> Any:
        asked = {"namespace": self._namespace, "prefix": prefix, "limit": limit}
        place = {} if cursor is None else {"cursor": cursor}
        return await self._send("KvScan", {**asked, **place, "shared": False})

    async def first(self, limit: int, prefix: str = "") -> list[tuple[str, int]]:
        """The key and the version of the first ``limit`` records, in the order of the keys."""
        page = await self._page(prefix, limit)
        return [(str(row["key"]), int(row["version"])) for row in page["entries"]]

    async def under(
        self, prefix: str, limit: int
    ) -> AsyncIterator[tuple[str, dict[str, Any], int]]:
        """Every record whose key begins with ``prefix``, read ``limit`` at a time."""
        async for page in all_pages(lambda at: self._page(prefix, limit, at)):
            for row in page["entries"]:
                record = json.loads(bytes(row["value"]))
                yield str(row["key"]), record, int(row["version"])

    async def taken(self, key: str, version: int) -> bool:
        """Remove ``key`` as it was read; only one of several callers gets ``True``."""
        receipt = await self._send(
            "KvCas",
            {
                "namespace": self._namespace,
                "key": key,
                "shared": False,
                "expected_version": version,
                "new": None,
            },
            # The engine answers a repeated key as before, so each caller has one of its own.
            f"{self._namespace}:{key}:{version}:{uuid.uuid4().hex}",
        )
        return bool(isinstance(receipt, Mapping) and receipt.get("swapped"))

    async def drop(self, key: str) -> None:
        """Remove ``key`` whatever stands there."""
        found = await self.get(key)
        if found is not None:
            await self.remove(key, found[1])

    async def remove(self, key: str, version: int) -> None:
        """Remove ``key`` as it was read; one that changed since stays."""
        await self._send(
            "KvCas",
            {
                "namespace": self._namespace,
                "key": key,
                "shared": False,
                "expected_version": version,
                "new": None,
            },
            f"{self._namespace}:{key}:{version}:removed",
        )

    def _write_key(self, key: str, expected_version: int, raw: bytes) -> str:
        """One key for one content, so another writer's record is no repeat of it."""
        digest = hashlib.sha256(raw).hexdigest()
        return f"{self._namespace}:{key}:{expected_version}:{digest}"
