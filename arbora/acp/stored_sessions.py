"""List, load and delete the sessions of a person over ACP (ARBORA-ACP-R001.11.5)."""

from __future__ import annotations

from collections.abc import Awaitable
from typing import Any, NoReturn, Protocol

import acp
from acp import schema

from .client_words import validate_session_options, wants_folder_only
from .folder_sessions import (
    CallerSessions,
    Holder,
    SessionElsewhere,
    SessionUnknown,
    Stored,
)

__all__ = ["StoredSessions", "session_capabilities"]


class _Host(Holder, Protocol):
    """What the agent of a connection does for its stored sessions."""

    async def reopen(self, session_id: str, folder: str, *, alone: bool) -> None:
        """Ask the rights again and open the session here, without any standing yes."""

    async def _send_update(self, session_id: str, update: Any) -> None: ...


def session_capabilities(stored: Any) -> schema.SessionCapabilities:
    """What a client may do with its sessions."""
    return schema.SessionCapabilities(
        close=schema.SessionCloseCapabilities(),
        list=schema.SessionListCapabilities() if stored else None,
    )


def _refusal(reason: str) -> acp.RequestError:
    return acp.RequestError(-32001, "Session refused", {"reason": reason})


async def _found[T](asked: Awaitable[T]) -> T:
    """The answer, or one refusal that does not say why there is no such session."""
    try:
        return await asked
    except SessionUnknown:
        raise acp.RequestError.invalid_params({"reason": "unknown_session"}) from None
    except SessionElsewhere:
        raise _refusal("session_open_elsewhere") from None


class StoredSessions:
    """The session requests of one connection."""

    def __init__(self, host: _Host, sessions: CallerSessions, most: int) -> None:
        self._host = host
        self._sessions = sessions
        #: The bytes of earlier turns that one load sends.
        self._most = most

    async def list(self, folder: str | None) -> schema.ListSessionsResponse:
        found = await self._sessions.listed(folder)
        return schema.ListSessionsResponse(
            sessions=[
                schema.SessionInfo(
                    session_id=one.id,
                    cwd=one.label,
                    title=one.title,
                    updated_at=one.updated_at,
                )
                for one in found
            ]
        )

    async def load(
        self, session_id: str, cwd: str, said: Any
    ) -> schema.LoadSessionResponse:
        """Bring a session back: its turns, its folder, and the state of each effect."""
        stored = await _found(self._sessions.stored(session_id))
        if cwd != stored.label:
            raise acp.RequestError.invalid_params({"reason": "another_folder"})
        take = isinstance(said, dict) and said.get("take") is True
        await self._host.reopen(session_id, stored.label, alone=wants_folder_only(said))
        try:
            await self.hold(session_id, take=take)
            left_out = await self._replay(session_id, stored)
            effects = await self._sessions.effects(stored)
        except BaseException:
            await self._host.let_go(session_id)
            raise
        told = {"folder": stored.label, "leftOut": left_out, "effects": effects}
        return schema.LoadSessionResponse(field_meta={"arbora": told})

    async def _replay(self, session_id: str, stored: Stored) -> int:
        turns, left_out = await self._sessions.turns(stored, self._most)
        for asked, answer in turns:
            for text, update in (
                (asked, acp.update_user_message_text),
                (answer, acp.update_agent_message_text),
            ):
                if text:
                    await self._host._send_update(session_id, update(text))
        return left_out

    async def hold(self, session_id: str, *, take: bool = False) -> None:
        await _found(self._sessions.hold(session_id, self._host, take=take))

    def let_go(self, session_id: str) -> None:
        self._sessions.let_go(session_id, self._host)

    async def delete(self, session_id: str) -> None:
        """End the session wherever it is open, then take its label off its runs."""
        await _found(self._sessions.stored(session_id))
        await self.hold(session_id, take=True)
        await self._host.let_go(session_id)
        self.let_go(session_id)
        await _found(self._sessions.delete(session_id))


class SessionRequests:
    """The ACP requests about sessions, for the agent of a connection."""

    #: Absent where no conversation is kept; the host sets it before the first request.
    stored: StoredSessions | None = None

    def _kept(self, method: str) -> StoredSessions:
        self._require_ready()
        if self.stored is None:
            raise acp.RequestError.method_not_found(method)
        return self.stored

    def _require_ready(self) -> None:
        """Refuse a request before the connection has introduced itself."""
        raise NotImplementedError

    async def _delete(self, session_id: str) -> dict[str, Any]:
        await self._kept("session/delete").delete(session_id)
        return {}

    async def list_sessions(
        self, cwd: str | None = None, cursor: str | None = None, **kwargs: Any
    ) -> schema.ListSessionsResponse:
        return await self._kept("session/list").list(cwd)

    async def load_session(
        self,
        cwd: str,
        session_id: str,
        mcp_servers: list[Any] | None = None,
        additional_directories: list[str] | None = None,
        **kwargs: Any,
    ) -> schema.LoadSessionResponse:
        kept = self._kept("session/load")
        validate_session_options(cwd, additional_directories, mcp_servers)
        return await kept.load(session_id, cwd, kwargs.get("arbora"))

    async def authenticate(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise acp.RequestError.method_not_found("authenticate")

    async def set_session_mode(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise acp.RequestError.method_not_found("session/set_mode")

    async def set_config_option(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise acp.RequestError.method_not_found("session/set_config_option")

    async def fork_session(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise acp.RequestError.method_not_found("session/fork")

    async def resume_session(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise acp.RequestError.method_not_found("session/resume")
