"""Whether a conversation or a coding session belongs to the caller (ARBORA-OPS-R918.29.1)."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from typing import Any

from arbora.folder_runs import SESSION_KEY
from arbora.security.session import use_session

__all__ = ["OwnSessions"]

#: The engine looks through its rows a page at a time, and a page can be empty.
_MAX_PAGES = 256


class OwnSessions:
    """Knows the sessions of a caller from their runs and from their open connections."""

    def __init__(self, service: Any) -> None:
        self._authority = service.authority
        #: Which connection holds each open coding session, by its owner and its id. A
        #: session in which nothing was asked yet has no run; the host binds the table.
        self.held: Mapping[Any, Any] = {}

    async def has(self, session: Any, session_id: str) -> bool:
        owner = str(self._authority._owner_ref(session))
        if (owner, session_id) in self.held:
            return True
        return await asyncio.to_thread(self._has_run, session, owner, session_id)

    def _has_run(self, session: Any, owner: str, session_id: str) -> bool:
        with use_session(session):
            return any(
                self._finds(str(session.tenant), owner, {key: session_id})
                for key in ("a2a_context_id", SESSION_KEY)
            )

    def _finds(self, tenant: str, owner: str, match: Mapping[str, str]) -> bool:
        """Whether a run of the owner matches; what the engine found is checked again."""
        works, cursor = self._authority.work_engine().work_items, None
        for _ in range(_MAX_PAGES):
            page = works.list(
                tenant=tenant,
                kind="orchestrator_task",
                metadata_match={"a2a_owner_ref": owner, **match},
                cursor=cursor,
                limit=1,
            )
            if any(self._is_match(item, owner, match) for item in page["items"]):
                return True
            cursor = page.get("next_cursor")
            if cursor is None:
                return False
        return False

    def _is_match(self, item: Any, owner: str, match: Mapping[str, str]) -> bool:
        return self._authority._owned(item, owner) and match.items() <= (
            item["metadata"].items()
        )
