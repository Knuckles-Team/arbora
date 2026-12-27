"""One ACP connection of a signed-in person, or of the person at a local arbora.

Its caller is read again with every request, and it can not change under a connection.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from arbora.core.agent_names import OWN_WORK_SCOPE, with_own_work
from arbora.security.anonymous import admitted_actor
from arbora.security.settings import security_settings

from .adapter import HostedACPAgent
from .client_folders import ClientFolderAccess, peer_of
from .limits import QUESTION_ROOM, AcpLimits, show_thinking
from .run_updates import RunUpdates
from .session_policy import PrincipalContext
from .turns import Turn

if TYPE_CHECKING:
    from .central_runtime import CentralACPFactory


def _require_rights(caller: Any) -> None:
    if not {"kg:read", OWN_WORK_SCOPE} <= with_own_work(caller.effective_scopes):
        raise PermissionError("Task execution and readback scopes required")


class CentralConnection:
    """The present caller of one connection, and the turns of its sessions."""

    def __init__(self, factory: CentralACPFactory, config: Any, authority: Any) -> None:
        from .http_transport import _authorization_profile

        self._profile = _authorization_profile
        self._factory = factory
        self._config = config
        self._anonymous = admitted_actor(authority.actor)
        self._bound = _authorization_profile(authority, config)
        self._caller: Any = None
        self._peer = ""
        self._used: set[str] = set()
        self._agent: Any = None

    def current(self) -> Any:
        return self._caller

    def require_sign_in(self) -> None:
        """A connection has a verified person, or it is at an arbora without sign-in."""
        if self._anonymous or security_settings(self._config).auth_jwt_issuer:
            return
        raise PermissionError("Configured central bearer issuer required")

    async def admit(self, request: Any, authority: Any) -> None:
        caller = await self._factory.invocation.authenticator.authenticate(request)
        if self._profile(authority, self._config) != self._bound:
            raise PermissionError("Connection authorization profile changed")
        self._require_exact(caller, authority)
        _require_rights(caller)
        self._require_same(caller)
        self._caller, self._peer = caller, peer_of(request)

    def _require_exact(self, caller: Any, authority: Any) -> None:
        known = caller.authenticated or self._anonymous
        if caller.session != authority or not known:
            raise PermissionError("Exact verified HTTP authority required")

    def _require_same(self, caller: Any) -> None:
        if self._caller is None:
            return
        if replace(caller, request_id="") != replace(self._caller, request_id=""):
            raise PermissionError("Verified operation authority changed")

    def agent(self, principal: Callable[[], PrincipalContext | None]) -> HostedACPAgent:
        limits = AcpLimits.from_config()
        agent = HostedACPAgent(
            principal,
            policy=limits.policy,
            trusted_roots=self._factory.roots,
            hosted_turn=self._turn,
            closed=self._closed,
            transport_admission=self.admit,
            max_sessions=limits.sessions,
            max_prompt_bytes=limits.prompt_bytes,
            max_output_bytes=limits.turn_bytes,
            max_answer_bytes=limits.request_bytes,
            max_question_bytes=max(limits.frame_bytes - QUESTION_ROOM, 1),
            client_folders=self._require_folder_access,
            show_thinking=show_thinking,
        )
        agent.declared = self._factory.owner.runs.declared
        agent.stored = self._factory.folders.stored(
            agent,
            lambda: self._caller.session,
            most=limits.turn_bytes // 2,
            ask=self._ask,
        )
        self._agent = agent
        return agent

    async def _turn(self, session_id: str, text: str, updates: RunUpdates) -> None:
        if self._agent.in_client_folder(session_id):
            turn = await self._factory.folders.turn(
                self._agent,
                session_id,
                text,
                updates,
                current=self.current,
                ask=self._ask,
            )
        else:
            turn = self._single_turn(session_id, text, updates)
        await self._factory.run(self.current, turn)

    def _single_turn(self, session_id: str, text: str, updates: RunUpdates) -> Turn:
        """The one turn of a session in a folder of the server."""
        if session_id in self._used:
            raise RuntimeError("Central ACP continuation unavailable")
        self._used.add(session_id)
        return Turn(text, updates.observe)

    async def _closed(self, session_id: str) -> None:
        self._used.discard(session_id)
        self._agent.stored.let_go(session_id)

    async def _ask(self, op: str, params: dict[str, Any]) -> dict[str, Any]:
        return await self._factory.asked_by_person(self._caller, op, params)

    def _require_folder_access(self) -> None:
        ClientFolderAccess(lambda: self._caller.session, self._peer).require()
