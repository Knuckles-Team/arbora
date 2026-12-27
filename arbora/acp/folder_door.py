"""The host side of sessions in the folder of a person (ARBORA-ACP-R001.11.4)."""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from contextvars import copy_context
from dataclasses import replace
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import acp

from arbora.access.bypass_judgement import Act
from arbora.agent_runs import begin_run_effect

from .bypass_here import FolderBypass, Lets, bypass_for
from .carried_turn import CarriedTurn, carried
from .client_transport import ClientTransport
from .coding_session import EffectDecision
from .effect_book import EffectBook, engine_keep
from .folder_run import CODING_AGENT, FolderRun, folder_notes, notes_card
from .folder_sessions import CallerSessions, FolderSessions, Holders
from .limits import AcpLimits, folder_only
from .outgoing import Standing, never_stands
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


def _standing(here: CarriedTurn) -> Standing:
    """What a yes for this session covers, as long as the session is there."""

    def stands(name: str, answer: str | None) -> EffectDecision:
        if not here.ready:
            return never_stands(name, answer)
        session = here.agent._session(here.session_id)
        return here.agent._admission.by_standing(session.admission, name, answer)

    return stands


def _while_there(here: CarriedTurn, lets: Lets) -> Lets:
    """The bypass is a word of a person whose sign-in counts at this moment."""

    async def lets_now(act: Act) -> bool:
        return here.ready and await lets(act)

    return lets_now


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
    ) -> Turn:
        """The next run of a session, with the client side that the host binds to it."""
        from .turns import Turn

        await _free(agent, session_id)
        here = carried(agent, session_id)
        limits = AcpLimits.from_config()
        person = here.caller().session.actor.actor_id
        book = EffectBook(self._keep, person=person, session=session_id)
        bypass = FolderBypass(
            _while_there(here, bypass_for(self._approvals, here.caller, session_id)),
            lambda: here.session,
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
            await here.send(notes_card(uuid4().hex, notes))
        side = FolderRun(
            session=session_id,
            label=agent.label_of(session_id),
            transport=transport,
            person=here,
            book=book,
            tools=agent.client_tools,
            limits=limits.tools,
            notes=notes.said(limits.notes_bytes) if notes else "",
            questions=RunQuestions(session_id, here, here.ask_arbora, copy_context()),
            standing=_standing(here),
            bypass=bypass,
            alone=folder_only() or agent.folder_only(session_id),
        )
        turn = Turn(text, updates.observe, session_id, CODING_AGENT, side, here)
        return replace(turn, model=agent.model_of(session_id))
