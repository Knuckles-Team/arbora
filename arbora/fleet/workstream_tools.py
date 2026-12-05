"""The session tool set of a workstream, wired to the multiplexer (ARBORA-HARNESS-PLUGINS-R017).

One late-bound holder joins the two ends. ``workstream.attach`` tells it which
harness session a principal attached, so the multiplexer's per-session loads can
be recorded on that session's workstream (R017.1). The same holder answers the
attach restore: for each recorded tool it reports the current schema digest, or
``gone``, or ``denied``, and loads the tool into the session (R017.2).
"""

from __future__ import annotations

import logging
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from arbora.api.registry import Surface

logger = logging.getLogger(__name__)

#: Attached sessions kept at once; the least recently attached is forgotten first.
CAPACITY = 4096

Invoke = Callable[[str, Any, Any, Any], Awaitable[Any]]
SessionKey = Callable[[Any], str | None]


def _identity(tool: Mapping[str, str]) -> tuple[str, str, str]:
    return tool["server"], tool["tool"], tool["schema_digest"]


class WorkstreamTools:
    """Late-bound: the served composition builds it, the fleet composition binds it."""

    def __init__(self) -> None:
        self._ops: Any = None
        self._invoke: Invoke | None = None
        self._session_key: SessionKey = lambda _caller: None
        self._attached: OrderedDict[str, str] = OrderedDict()
        self._restoring: set[str] = set()
        #: Tools already recorded for an attached session: a repeat call writes nothing.
        self._seen: set[tuple[str, str, str, str]] = set()

    def bind(self, ops: Any, invoke: Invoke, session_key: SessionKey) -> None:
        self._ops, self._invoke, self._session_key = ops, invoke, session_key

    def note_attached(self, caller: Any, harness_session_id: str) -> None:
        key = self._session_key(caller)
        if key is None:
            return
        self._attached[key] = harness_session_id
        self._seen = {entry for entry in self._seen if entry[0] != key}
        self._attached.move_to_end(key)
        while len(self._attached) > CAPACITY:
            self._attached.popitem(last=False)

    def forget(self, caller: Any, harness_session_id: str) -> None:
        key = self._session_key(caller)
        if key is not None and self._attached.get(key) == harness_session_id:
            del self._attached[key]

    async def record(self, caller: Any, tools: list[dict[str, str]]) -> None:
        """Record loaded tools on the attached session's workstream; none attached, none recorded."""
        key = self._session_key(caller)
        session = self._attached.get(key) if key is not None else None
        if session is None or key in self._restoring or self._invoke is None:
            return
        import secrets

        fresh = [t for t in tools if (key, *_identity(t)) not in self._seen]
        if not fresh:
            return
        await self._invoke(
            "workstream.tools.record",
            {"harness_session_id": session, "tools": fresh},
            caller,
            Surface.MCP,
            idempotency_key="tools:" + secrets.token_hex(8),
        )
        self._seen.update((key, *_identity(t)) for t in fresh)

    async def resolve(
        self, context: Any, server: str, tool: str
    ) -> Mapping[str, str] | None:
        """The current state of one recorded tool for the attaching caller, loaded when usable."""
        ops, caller = self._ops, context.caller
        key = self._session_key(caller)
        if ops is None or key is None:
            return None
        status = await ops.tool_status(caller, server, tool)
        if status["status"] != "ok":
            return status
        self._restoring.add(key)
        try:
            await ops.load_tools(caller, key, [status["item"]])
        except Exception:  # a tool that cannot load is dropped, not fatal
            logger.warning("restoring a workstream tool failed", exc_info=True)
            return {"status": "denied"}
        finally:
            self._restoring.discard(key)
        return status


__all__ = ["WorkstreamTools"]
