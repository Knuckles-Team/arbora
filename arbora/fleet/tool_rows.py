"""The one reader of a server's tool rows (ARBORA-FLEET-R073.2).

Every site that lists, counts or filters one server's tools reads them through a
``ToolRowReader``. Two implementations exist; ``tool_row_reader`` builds the engine one:

* ``EngineToolRows`` pages the rows from the engine by server name through component
  search (R073.1). The process keeps a count and one digest per probed server, never
  the rows, so its resident catalog state is flat in catalog size.
* ``ProbeToolRows`` answers from the probe result the caller holds. It is the default
  of a multiplexer that has no engine port bound.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from typing import Any, Protocol, runtime_checkable

#: The most rows the engine gives in one page.
PAGE = 256


@runtime_checkable
class ToolRowReader(Protocol):
    """Read one server's tool rows: ``{name, description, inputSchema, ...}``."""

    async def rows(
        self, server: str, info: Mapping[str, Any], *, schemas: bool = False
    ) -> list[dict[str, Any]]:
        """Every tool row of ``server``; ``schemas`` also reads each input schema."""
        ...

    async def count(self, server: str, info: Mapping[str, Any]) -> int:
        """How many tools ``server`` serves; reads no row body."""
        ...

    def resident(self, info: dict[str, Any]) -> dict[str, Any]:
        """What the process keeps of one probe result (the same object, slimmed or not)."""
        ...


class ProbeToolRows:
    """The rows of the probe result the caller already holds, copied per read."""

    async def rows(
        self, server: str, info: Mapping[str, Any], *, schemas: bool = False
    ) -> list[dict[str, Any]]:
        return [
            dict(item) for item in info.get("tools") or () if isinstance(item, Mapping)
        ]

    async def count(self, server: str, info: Mapping[str, Any]) -> int:
        return len(info.get("tools") or ())

    def resident(self, info: dict[str, Any]) -> dict[str, Any]:
        return info


def tools_digest(rows: Sequence[Mapping[str, Any]]) -> str:
    """One digest of a server's tool names and descriptions, order independent."""
    material = sorted((str(r.get("name")), str(r.get("description", ""))) for r in rows)
    return hashlib.sha256(json.dumps(material).encode()).hexdigest()


def listed_digest(info: Mapping[str, Any] | None) -> str | None:
    """The digest of what a probe listed; ``None`` when it did not answer the list."""
    if not info or info.get("error") or "tools" not in info:
        return None
    kept = info.get("tools_digest")
    return str(kept) if kept else tools_digest(info["tools"])


def _cursor_after(page: Any, asked: Any) -> Any:
    """Where the next page begins; a page that leads to itself would never end."""
    if page.next_cursor is not None and page.next_cursor == asked:
        raise RuntimeError("the engine repeats a page of tools")
    return page.next_cursor


class EngineToolRows:
    """Tool rows paged from the engine by server name, never held in the process."""

    def __init__(
        self,
        port: Any,
        *,
        tenant_id: str,
        scope: Callable[[], AbstractContextManager[Any]],
    ) -> None:
        self._port = port
        self._tenant_id = tenant_id
        self._scope = scope

    async def _entries(self, server: str) -> list[Any]:
        from arbora.api.domain.fleet.catalog_reader import ComponentSearchRequest

        entries: list[Any] = []
        cursor: Any = None
        with self._scope():
            while True:
                page = await self._port.search_components(
                    ComponentSearchRequest(
                        tenant_id=self._tenant_id,
                        kinds=("tool",),
                        limit=PAGE,
                        cursor=cursor,
                        server_name=server,
                    )
                )
                entries.extend(page.entries)
                cursor = _cursor_after(page, cursor)
                if cursor is None:
                    return entries

    async def _schema(self, entry: Any) -> dict[str, Any]:
        from arbora.fleet.catalog_items import _engine_input_schema

        with self._scope():
            content = await self._port.component_content(
                tenant_id=self._tenant_id,
                component_id=entry.component_id,
                entry_revision=entry.entry_revision,
            )
        return _engine_input_schema(content.body)

    async def rows(
        self, server: str, info: Mapping[str, Any], *, schemas: bool = False
    ) -> list[dict[str, Any]]:
        if info.get("tools"):
            # The process still holds them: the engine has no pack of this server.
            return await ProbeToolRows().rows(server, info, schemas=schemas)
        return await self._engine_rows(server, schemas=schemas)

    async def _engine_rows(self, server: str, *, schemas: bool) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for entry in await self._entries(server):
            row: dict[str, Any] = {
                "name": entry.upstream_name,
                "description": entry.summary,
            }
            if schemas:
                row["inputSchema"] = await self._schema(entry)
            rows.append(row)
        return rows

    async def count(self, server: str, info: Mapping[str, Any]) -> int:
        return len(info.get("tools", ())) or len(await self._entries(server))

    def resident(self, info: dict[str, Any]) -> dict[str, Any]:
        """Keep the count and one digest; the rows are the engine's."""
        rows = [r for r in info.get("tools") or () if isinstance(r, Mapping)]
        info["tool_count"] = len(rows)
        info["tools_digest"] = tools_digest(rows)
        info["tools"] = []
        return info


def tool_row_reader(
    port: Any, *, tenant_id: str, scope: Callable[[], AbstractContextManager[Any]]
) -> ToolRowReader:
    """The engine reader: the component search filters by server and upstream name."""
    return EngineToolRows(port, tenant_id=tenant_id, scope=scope)


__all__ = [
    "EngineToolRows",
    "ProbeToolRows",
    "ToolRowReader",
    "listed_digest",
    "tool_row_reader",
    "tools_digest",
]
