"""How a start reads the engine library: as arbora's process, by digest (ARBORA-OPS-R872)."""

from __future__ import annotations

import json
import logging
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from arbora.api.domain.agent_host.agent_refusal import AgentStartRefused
from arbora.builtin_agents.content import sha256
from arbora.core.answer_json import answer_default
from arbora.core.own_question import OwnQuestionRefused

__all__ = ["LibraryReads", "Send", "log_failed"]

#: ``(method, params, tenant)`` as arbora's process.
Send = Callable[[str, dict[str, Any], str], Awaitable[Any]]

logger = logging.getLogger(__name__)


def log_failed(asked: str, failed: Exception) -> None:
    """The person reads that the check did not run; the operator reads why, by code."""
    code = getattr(failed, "code", None) or type(failed).__name__
    logger.warning("an agent was not started: %s did not answer (%s)", asked, code)


def _refusal(method: str, failed: Exception) -> AgentStartRefused:
    if isinstance(failed, OwnQuestionRefused):
        return AgentStartRefused("arbora_may_not_ask", failed.asked)
    log_failed(method, failed)
    return AgentStartRefused("agent_check_unavailable")


class _Kept[Value]:
    """What one digest names, so it can not change; the oldest goes when it is too much."""

    def __init__(self, size: Callable[[Value], int], most: int) -> None:
        self._size, self._most = size, most
        self._held: OrderedDict[tuple[str, ...], Value] = OrderedDict()
        self._bytes = 0

    def get(self, key: tuple[str, ...]) -> Value | None:
        if key in self._held:
            self._held.move_to_end(key)
        return self._held.get(key)

    def put(self, key: tuple[str, ...], value: Value) -> Value:
        if key not in self._held:
            self._held[key] = value
            self._bytes += self._size(value)
        while self._bytes > self._most:
            _key, oldest = self._held.popitem(last=False)
            self._bytes -= self._size(oldest)
        return value


#: How much arbora keeps of the records and of the texts, of all tenants together.
KEPT_BYTES = 16 * 1024 * 1024


def _record_size(record: Mapping[str, Any]) -> int:
    return len(json.dumps(record, default=answer_default))


def _revision(rows: Any, digest: str) -> Mapping[str, Any]:
    for row in rows if isinstance(rows, list) else ():
        if row.get("definition_digest") == digest:
            return dict(row)
    raise AgentStartRefused("agent_check_unavailable")


class LibraryReads:
    """Reads of the library; unbound, each one refuses the start.

    Records and texts that a digest names are read once (ARBORA-HOST-R053.7). That says
    nothing about their use: each start asks :meth:`require_in_use` for every part.
    """

    def __init__(self, send: Send | None = None, *, kept_bytes: int = KEPT_BYTES):
        self.send = send
        self._records = _Kept(_record_size, kept_bytes)
        self._texts = _Kept[bytes](len, kept_bytes)

    async def ask(self, method: str, op: dict[str, Any], tenant: str) -> Any:
        if self.send is None or not tenant:
            raise AgentStartRefused("agent_check_unavailable")
        try:
            return await self.send(method, {"op": op}, tenant)
        except Exception as failed:
            raise _refusal(method, failed) from failed

    async def require_in_use(self, component_id: str, tenant: str) -> None:
        """The part is still published."""
        op = {"op": "current", "component_id": component_id, "tenant_id": tenant}
        part = await self.ask("AgentComponent", op, tenant)
        if not isinstance(part, Mapping) or part.get("component_id") != component_id:
            raise AgentStartRefused("agent_check_unavailable")
        if part.get("lifecycle") != "published":
            raise AgentStartRefused("agent_part_removed")

    async def pinned(self, pin: Mapping[str, Any], tenant: str) -> Mapping[str, Any]:
        """The component revision a pin names, by its digest and not by its head."""
        name, digest = str(pin["component_id"]), str(pin["definition_digest"])
        kept = self._records.get((tenant, name, digest))
        if kept is not None:
            return dict(kept)
        op = {"op": "history", "component_id": name, "tenant_id": tenant}
        row = _revision(await self.ask("AgentComponent", op, tenant), digest)
        return dict(self._records.put((tenant, name, digest), row))

    async def text(self, pin: Mapping[str, Any], tenant: str) -> str:
        """The text of the pinned part, compared with the digest of its record."""
        stored = await self.pinned(pin, tenant)
        digest = str(stored.get("content_digest"))
        data = self._texts.get((tenant, digest))
        if data is None:
            data = await self._body(pin, stored, tenant)
            if not data.strip() or sha256(data) != digest:
                raise AgentStartRefused("agent_without_instructions")
            self._texts.put((tenant, digest), data)
        return data.decode("utf-8", errors="strict")

    async def _body(
        self, pin: Mapping[str, Any], stored: Mapping[str, Any], tenant: str
    ) -> bytes:
        op = {
            "op": "content",
            "request": {
                "tenant_id": tenant,
                "component_id": pin["component_id"],
                "entry_revision": stored["entry_revision"],
            },
        }
        answer = await self.ask("AgentComponent", op, tenant)
        body = answer.get("body") if isinstance(answer, Mapping) else None
        return bytes(body or b"")
