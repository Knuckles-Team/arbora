"""What arbora keeps about a person and that person must not change (ARBORA-OPS-R918.74).

The state of a run, a held grant and an admission limit or prove something for their own
person. In the memory of the caller the person could rewrite them. They live in the key
space of arbora's own process instead, which the engine shows to nobody else, and the
person is a part of each key.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from arbora.api.ops.engine_calls import (
    caller_graph,
    process_client,
    send_on_client,
    unavailable,
)

__all__ = ["Kept", "PersonRecords", "TenantRecords"]

_READ, _WRITE = "kv:read", "kv:write"
_PAGE = 200


@dataclass(frozen=True, slots=True)
class Kept:
    """One record and its version; version 0 stands for an absent one."""

    value: Mapping[str, Any] | None = None
    version: int = 0


def _kept(entry: Any) -> Kept:
    if not isinstance(entry, Mapping) or "value" not in entry:
        return Kept()
    raw = entry["value"]
    held = json.loads(raw if isinstance(raw, str) else bytes(raw))
    return Kept(held, int(entry.get("version", 0)))


class TenantRecords:
    """The records of one namespace that belong to the whole tenant."""

    def __init__(self, context: Any, namespace: str) -> None:
        self._context, self._namespace = context, namespace

    def _key(self, name: str) -> str:
        """The engine keeps the key spaces of two tenants apart."""
        return name

    async def read(self, name: str) -> Kept:
        address = {"namespace": self._namespace, "key": self._key(name)}
        return _kept(await self._send("KvGet", address, _READ))

    async def swap(self, name: str, value: Mapping[str, Any], version: int) -> Kept:
        """Write ``value`` over ``version``; the answer has no value when another won."""
        request = {
            "namespace": self._namespace,
            "key": self._key(name),
            "expected_version": version,
            "new": json.dumps(dict(value), sort_keys=True).encode(),
        }
        answer = await self._send("KvCas", request, _WRITE)
        found = answer if isinstance(answer, Mapping) else {}
        now = int(found.get("version", 0))
        return Kept(value if found.get("swapped") else None, now)

    async def each(self) -> dict[str, Kept]:
        """Every record of the owner by its name."""
        prefix, found = self._key(""), dict[str, Kept]()
        request: dict[str, Any] = {
            "namespace": self._namespace,
            "prefix": prefix,
            "limit": _PAGE,
        }
        while True:
            page = await self._send("KvScan", dict(request), _READ)
            for row in page.get("entries", ()):
                found[str(row["key"]).removeprefix(prefix)] = _kept(row)
            if not page.get("next_cursor"):
                return found
            request["cursor"] = page["next_cursor"]

    async def _send(self, method: str, params: dict[str, Any], scope: str) -> Any:
        """Send as the process and never as the caller, who could then change the record."""
        graph = await caller_graph(self._context)
        async with process_client(self._context, scope) as client:
            if client is None:
                raise unavailable("arbora has no process identity to keep records with")
            return await send_on_client(client, method, params, graph, key=None)


class PersonRecords(TenantRecords):
    """The records of one namespace that belong to the caller."""

    def _key(self, name: str) -> str:
        who = hashlib.sha256(str(self._context.caller.principal).encode()).hexdigest()
        return f"{who}/{name}"
