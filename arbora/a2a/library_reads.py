"""How a start reads the engine library: as arbora's process, by digest (ARBORA-OPS-R872)."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from arbora.api.domain.agent_host.agent_refusal import AgentStartRefused
from arbora.builtin_agents.content import sha256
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


class LibraryReads:
    """Reads of the library; unbound, each one refuses the start."""

    def __init__(self, send: Send | None = None) -> None:
        self.send = send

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
        op = {
            "op": "history",
            "component_id": pin["component_id"],
            "tenant_id": tenant,
        }
        rows = await self.ask("AgentComponent", op, tenant)
        for row in rows if isinstance(rows, list) else ():
            if row.get("definition_digest") == pin["definition_digest"]:
                return dict(row)
        raise AgentStartRefused("agent_check_unavailable")

    async def text(self, pin: Mapping[str, Any], tenant: str) -> str:
        """The text of the pinned part, compared with the digest of its record."""
        stored = await self.pinned(pin, tenant)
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
        data = bytes(body or b"")
        if not data.strip() or sha256(data) != stored.get("content_digest"):
            raise AgentStartRefused("agent_without_instructions")
        return data.decode("utf-8", errors="strict")
