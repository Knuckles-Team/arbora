"""The fake served door of the mounted-view tests (ARBORA-CATALOG-PROJECTION-R008).

One ``invoke`` callable answering the served operations from a stated
universe: the view tests (R008.1, R008.2, R008.4, R008.5) and the mount
tests (R008, R008.6) drive the same door shape, so the universe, the served
operation set and the recording live here once.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from arbora.client import catalog_view
from arbora.client.http import OperationError

#: The five served operations the view may read through (R008 rollup).
SERVED_OPS = frozenset(
    {
        "fleet.catalog.list",
        "fleet.catalog.search",
        "fleet.prompts.get",
        "fleet.resources.read",
        "fleet.call",
    }
)


class _Door:
    """The fake served door: answers the served reads from a stated universe.

    It records every call and answers only the operations the view may read
    through; an operation outside them refuses with a typed error, so a test
    that let the view open a second path fails. Member pages are addressed by
    their index as the cursor string; a member listed in ``hanging`` has a
    listing read that never returns.
    """

    def __init__(
        self,
        members: list[str],
        member_pages: dict[str, list[dict[str, Any]]],
        texts: dict[tuple[str, str], str] | None = None,
        prompts: dict[tuple[str, str], Any] | None = None,
        drop_text: bool = False,
        hanging: set[str] | None = None,
    ) -> None:
        self.members = members
        self.member_pages = member_pages
        self.texts = texts or {}
        self.prompts = prompts or {}
        self.drop_text = drop_text
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.now = 0.0
        #: ``(op_id, member-or-"*")`` refusals the door answers instead.
        self.errors: dict[tuple[str, str], OperationError] = {}
        self.hanging: set[str] = hanging or set()
        self.hang_event = asyncio.Event()

    async def __call__(self, op_id: str, params: Mapping[str, Any]) -> Any:
        self.calls.append((op_id, dict(params)))
        if op_id not in SERVED_OPS:
            raise OperationError("UNAVAILABLE", {"reason": f"unserved {op_id}"})
        member = self._member_of(params)
        await self._refuse_or_hang(op_id, member)
        if op_id == "fleet.catalog.list":
            return await self._answer_catalog_list(member, params)
        if op_id == "fleet.resources.read":
            return await self._answer_resource_read(member, params)
        if op_id == "fleet.prompts.get":
            return await self._answer_prompt_get(member, params)
        raise OperationError("UNAVAILABLE", {"reason": "unserved read"})

    def _member_of(self, params: Mapping[str, Any]) -> str:
        """The member one request addresses: a scoped member or ``*``."""
        servers = tuple(params.get("servers") or ())
        return servers[0] if servers else str(params.get("server") or "*")

    async def _refuse_or_hang(self, op_id: str, member: str) -> None:
        """The stated refusal or the hanging read, before any answer."""
        error = self.errors.get((op_id, member)) or self.errors.get((op_id, "*"))
        if error is not None:
            raise error
        if member in self.hanging:
            await self.hang_event.wait()
            raise AssertionError("the hanging read must never answer")

    async def _answer_catalog_list(self, member: str, params: Mapping[str, Any]) -> Any:
        if params.get("summary"):
            return {
                "items": [],
                "servers": [
                    {"server": name, "pack_status": "served"} for name in self.members
                ],
                "next_cursor": None,
            }
        pages = self.member_pages.get(member, [{"items": [], "next_cursor": None}])
        cursor = params.get("cursor")
        index = 0 if cursor is None else int(str(cursor))
        if index >= len(pages):
            raise OperationError("UNAVAILABLE", {"reason": "catalog cursor expired"})
        return pages[index]

    async def _answer_resource_read(
        self, member: str, params: Mapping[str, Any]
    ) -> Any:
        uri = str(params.get("uri") or "")
        if self.drop_text:
            return {"uri": uri, "mimeType": "text/plain"}
        text = self.texts.get((member, uri))
        if text is None:
            raise OperationError("NOT_FOUND", {"uri": uri})
        return {"uri": uri, "text": text, "mimeType": "text/plain"}

    async def _answer_prompt_get(self, member: str, params: Mapping[str, Any]) -> Any:
        rendered = self.prompts.get((member, str(params.get("name") or "")))
        if rendered is None:
            raise OperationError("NOT_FOUND", {"name": params.get("name")})
        return rendered

    def clock(self) -> float:
        return self.now

    def views(self) -> catalog_view.CatalogView:
        return catalog_view.CatalogView(self, self.clock)


def _item(member: str, kind: str, name: str, **extra: Any) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": f"fleet:{kind}:{member}/{name}",
        "server": member,
        "kind": kind,
        "name": name,
    }
    item.update(extra)
    return item


def _universe() -> _Door:
    """The stated universe: two members and every kind, one slash resource."""
    return _Door(
        ["m1", "m2"],
        {
            "m1": [
                {
                    "items": [
                        _item(
                            "m1",
                            "tool",
                            "alpha",
                            schema_fingerprint="sha256:alpha",
                            input_schema={"type": "object"},
                        ),
                        _item("m1", "resource", "doc"),
                        _item("m1", "resource", "a/b"),
                        _item("m1", "skill", "ship"),
                        _item("m1", "prompt", "greet"),
                    ],
                    "next_cursor": None,
                }
            ],
            "m2": [
                {"items": [_item("m2", "tool", "beta")], "next_cursor": None},
            ],
        },
        texts={
            ("m1", "doc"): "doc text",
            ("m1", "a/b"): "slash text",
            ("m1", "skill://ship/SKILL.md"): "skill body",
        },
        prompts={("m1", "greet"): {"name": "greet", "messages": []}},
    )
