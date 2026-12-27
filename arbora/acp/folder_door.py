"""The host side of sessions in the folder of a person (ARBORA-ACP-R001.11.4)."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from contextvars import copy_context
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import acp

from arbora.agent_runs import begin_run_effect

from .bypass_here import FolderBypass, bypass_for
from .client_transport import ClientTransport
from .coding_session import EffectDecision
from .effect_book import EffectBook, engine_keep
from .folder_run import CODING_AGENT, FolderRun, folder_notes, notes_card
from .folder_sessions import CallerSessions, FolderSessions, Holders
from .limits import AcpLimits, folder_only
from .outgoing import Standing
from .run_question import Ask, RunQuestions
from .run_updates import RunUpdates
from .stored_sessions import StoredSessions

if TYPE_CHECKING:
    from .adapter import HostedACPAgent
    from .turns import Turn

__all__ = ["FolderDoor"]


async def _free(agent: HostedACPAgent, session_id: str) -> None:
    """Refuse a turn while a run of the session works somewhere."""
    if agent.stored is not None:
        await agent.stored.free(session_id)


def _standing(agent: HostedACPAgent, session_id: str) -> Standing:
    """What a yes for this session covers, as long as the session is there."""

    def decided(name: str, answer: str | None) -> EffectDecision:
        session = agent._session(session_id)
        return agent._admission.by_standing(session.admission, name, answer)

    return decided


class FolderDoor:
    """One for the served process: the sessions of everybody and who holds each one."""

    def __init__(self, authority: Any, holders: Holders, approvals: Any = None) -> None:
        """``approvals`` is the check of the served arbora, which knows the bypass."""
        self._approvals = approvals
        self._sessions = FolderSessions(authority, holders)
        self._keep = engine_keep(lambda: authority._engine()[0])

    def stored(
        self,
        agent: HostedACPAgent,
        session: Callable[[], Any],
        *,
        most: int,
        ask: Ask,
    ) -> StoredSessions:
        """The sessions that the person of one connection can list and load."""

        async def stop(task_id: str) -> None:
            # A run that ended meanwhile refuses the stop. The next look decides.
            with contextlib.suppress(acp.RequestError):
                await ask("agents.tasks.cancel", {"task_id": task_id})

        mine = CallerSessions(self._sessions, session)
        return StoredSessions(agent, mine, most, stop)

    async def turn(
        self,
        agent: HostedACPAgent,
        session_id: str,
        text: str,
        updates: RunUpdates,
        *,
        current: Callable[[], Any],
        ask: Ask,
    ) -> Turn:
        """The next run of a session, with the client side that the host binds to it."""
        from .turns import Turn

        await _free(agent, session_id)
        limits, person = AcpLimits.from_config(), current().session.actor.actor_id
        book = EffectBook(self._keep, person=person, session=session_id)
        bypass = FolderBypass(
            bypass_for(self._approvals, current, session_id),
            lambda: agent._sessions.get(session_id),
        )
        transport = ClientTransport(
            agent,
            session_id,
            updates,
            book=book,
            gate=begin_run_effect,
            bypass=bypass,
        )
        notes = await folder_notes(transport, limits.notes_bytes)
        if notes is not None:
            await agent._send_update(session_id, notes_card(uuid4().hex, notes))
        side = FolderRun(
            session=session_id,
            label=agent.label_of(session_id),
            transport=transport,
            person=agent,
            book=book,
            tools=agent.client_tools,
            limits=limits.tools,
            notes=notes.said(limits.notes_bytes) if notes else "",
            questions=RunQuestions(session_id, agent, ask, copy_context()),
            standing=_standing(agent, session_id),
            bypass=bypass,
            alone=folder_only() or agent.folder_only(session_id),
        )
        return Turn(text, updates.observe, session_id, CODING_AGENT, side)
