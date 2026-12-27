"""One turn of a session and the connection that shows it (ARBORA-ACP-R001.11.18).

A connection ends when a laptop is closed or a sign-in is over. The run has rights of its
own and works on. Only what needs the machine of the person waits: a step in the folder and
a question. The next connection from the same place gets the turn as if it had always been
there.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Coroutine
from typing import TYPE_CHECKING, Any

import acp
from acp import schema
from meristem.host_ports import ClientCapabilityRefused, client_away

from arbora.agent_runs import require_run_effect
from arbora.core.tool_work import only_waits

from .limits import AcpLimits
from .shown_again import end_of, joined

if TYPE_CHECKING:
    from .adapter import HostedACPAgent

__all__ = ["CarriedTurn", "carried"]

logger = logging.getLogger(__name__)

#: A run that begins now is admitted within this time.
_BEGINS_IN_S = 5.0
#: A connection that broke is closed on this side within this time.
_CLOSES_IN_S = 5.0


def _message(asked: str) -> list[Any]:
    return [acp.update_user_message_text(asked)] if asked else []


class CarriedTurn:
    """What the parts of a turn know of the client side, whoever carries it now.

    A session without a ``place`` ends its turn with its connection.
    """

    def __init__(self, agent: HostedACPAgent, session_id: str, asked: str = "") -> None:
        self.agent, self.session_id = agent, session_id
        self._session: Any = agent._sessions.get(session_id)
        self.place: str = getattr(self._session, "place", "")
        self.task: asyncio.Task[schema.PromptResponse] | None = None
        #: The durable item of the run, once it is admitted.
        self.item_id = ""
        self.started = asyncio.Event()
        #: One connection after the other takes the turn.
        self.moving = asyncio.Lock()
        self._here = asyncio.Event()
        self._here.set()
        self._leaving: asyncio.Future[None] | None = None
        self._back_until = 0.0
        #: How often a run whose client is away is asked whether it may still go on.
        self._look_s = 0.0
        #: All that was shown, for the next connection; ``ACP_TURN_BYTES`` bounds it. The
        #: message of the person is its start; the client that sent it has it already.
        self._shown: list[Any] = _message(asked)
        self._moved = False
        self._forget: Callable[[], None] = lambda: None
        self._telling: asyncio.Task[None] | None = None

    @property
    def session(self) -> Any:
        """What the session keeps; it goes with the turn to the next connection."""
        return self.agent._sessions.get(self.session_id) or self._session

    @property
    def _left(self) -> asyncio.Future[None]:
        """Done once the connection that carries the turn now is gone."""
        if self._leaving is None:
            self._leaving = asyncio.get_running_loop().create_future()
        return self._leaving

    @property
    def attached(self) -> bool:
        return self._here.is_set()

    @property
    def ready(self) -> bool:
        """Whether a client is there whose person is signed in at this moment."""
        if not self.place:
            return True
        return self.attached and self.agent.signed_in(self.session_id)

    @property
    def over(self) -> bool:
        return self.task is not None and self.task.done()

    def require_open(self) -> None:
        """Refuse when the session ended before its turn; nobody hears it when away."""
        if self.ready:
            self.agent._session(self.session_id, touch=False)

    def turn_of(self, _session_id: str) -> CarriedTurn | None:
        """The turn itself holds the session while nobody is there."""
        return self

    def caller(self) -> Any:
        """The present caller of the connection that carries the turn."""
        return self.agent.connection.current()

    def note_run(self, item_id: str) -> None:
        self.item_id = item_id
        self.started.set()

    async def is_admitted(self) -> bool:
        """Whether the run has begun, after a short wait for a run that begins now."""
        try:
            await asyncio.wait_for(self.started.wait(), _BEGINS_IN_S)
        except TimeoutError:
            return False
        return True

    # -- the turn itself -------------------------------------------------------------

    async def run(
        self, work: Coroutine[Any, Any, schema.PromptResponse]
    ) -> schema.PromptResponse:
        """The end of the turn, for the connection that began it."""
        agent, left = self.agent, self._left
        self.task = self.session.active = asyncio.create_task(work)
        self.task.add_done_callback(self._ended)
        if not self.place:
            return await self.task
        both: set[asyncio.Future[Any]] = {self.task, left}
        await asyncio.wait(both, return_when=asyncio.FIRST_COMPLETED)
        if self.task.done():
            return self.task.result()
        raise agent._missing(self.session_id)

    def _ended(self, task: asyncio.Task[schema.PromptResponse]) -> None:
        session = self.session
        if session is not None:
            session.active = session.turn = None
        self._shown.clear()
        self._forget()
        if self._moved and self.attached:
            self._telling = asyncio.create_task(self._tell_end(task))
        elif not task.cancelled():
            task.exception()  # Nobody is there; the history tells how the run ended.

    async def _tell_end(self, task: asyncio.Task[schema.PromptResponse]) -> None:
        """A client that came later did not ask, so it has no answer to wait for."""
        said = {"sessionId": self.session_id, **end_of(task)}
        client: Any = self.agent._client
        if client is not None:
            try:
                await client.ext_notification("session/turn_ended", said)
            except ConnectionError:
                logger.info("the client left before the end of its turn was told")

    # -- one connection after the other ----------------------------------------------

    def leave(self, forget: Callable[[], None]) -> None:
        """The connection is gone, and the run works on; ``forget`` frees the session."""
        self._session = self.session
        self._forget = forget
        limits, now = AcpLimits.from_config(), asyncio.get_running_loop().time()
        self._look_s = limits.person_check_seconds
        self._back_until = now + limits.session_idle_seconds
        self._here.clear()
        if not self._left.done():
            self._left.set_result(None)

    async def attach(self, agent: HostedACPAgent) -> None:
        """Show the turn from its start to ``agent``, which carries it from here on."""
        session: Any = agent._sessions[self.session_id]
        client: Any = agent._client
        shown = 0
        while shown < len(self._shown):  # The run shows more meanwhile.
            some = self._shown[shown:]
            shown += len(some)
            for update in joined(some):
                await client.session_update(self.session_id, update)
        before = self._session
        session.output_bytes = before.output_bytes
        session.read_secrets = session.read_secrets or before.read_secrets
        session.active, session.turn = self.task, self
        self.agent, self._session, self._moved = agent, session, True
        self._leaving = None
        self._here.set()

    async def let_go(self, _session_id: str) -> None:
        """Another place has the session now, so the run ends."""
        if self.task is not None:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)

    # -- what the parts of the turn do at the client -----------------------------------

    async def present(self) -> HostedACPAgent:
        """The connection of the person, however long they are away."""
        if not self.ready:
            async with only_waits(for_a_person=True):
                with client_away():
                    await self._back()
        return self.agent

    async def _back(self) -> None:
        """Wait for the client; a stopped run and a lost right end the wait."""
        now = asyncio.get_running_loop().time
        while not self.ready:
            await require_run_effect()
            if not self.attached and now() > self._back_until:
                limit = AcpLimits.setting("session_idle_seconds")
                raise ClientCapabilityRefused("client_disconnected", limit=limit)
            await self._look()

    async def _look(self) -> None:
        if self.attached:  # A sign-in is over: it is renewed, or the connection ends.
            await asyncio.sleep(0.2)
            return
        try:
            await asyncio.wait_for(self._here.wait(), self._look_s)
        except TimeoutError:
            return

    async def at_client[T](
        self, step: Callable[[HostedACPAgent], Awaitable[T]], *, again: bool
    ) -> T:
        """The answer of the client to ``step``.

        When the connection breaks meanwhile, nobody knows whether the client did it. Only
        a step that changes nothing is sent ``again`` to the next connection.
        """
        while True:
            agent = await self.present()
            if not self.place:
                return await step(agent)
            answer = await self._unless_left(step(agent))
            if answer is not None:
                return answer.result()
            if not again:
                raise ClientCapabilityRefused("outcome_unknown")

    async def _unless_left[T](self, step: Awaitable[T]) -> asyncio.Future[T] | None:
        """The ended step; nothing when the connection went away before its answer."""
        asked, left = asyncio.ensure_future(step), self._left
        both: set[asyncio.Future[Any]] = {asked, left}
        try:
            await asyncio.wait(both, return_when=asyncio.FIRST_COMPLETED)
            if asked.done() and _broke(asked):
                await asyncio.wait({left}, timeout=_CLOSES_IN_S)
                return None if left.done() else asked
            return asked if asked.done() else None
        finally:
            if not asked.done():
                asked.cancel()
                await asyncio.gather(asked, return_exceptions=True)

    async def send(self, update: Any) -> None:
        """Show one update; what nobody sees now is shown when somebody is back."""
        if not self.place:
            await self.agent._send_update(self.session_id, update)
            return
        self.agent._charge(self.session, update, self.session_id)
        self._shown.append(update)
        client: Any = self.agent._client
        if self.ready and client is not None:
            try:
                await client.session_update(self.session_id, update)
            except ConnectionError:
                logger.info("a client left while its turn was shown")

    async def ask_person(
        self, session_id: str, call: Any, options: Any, about: Any
    ) -> str | None:
        """The answer of the person; a question that lost its client is asked again."""

        async def ask(agent: HostedACPAgent) -> tuple[str | None]:
            return (await agent.ask_person(session_id, call, options, about),)

        return (await self.at_client(ask, again=True))[0]

    async def tell_person(self, _session_id: str, update: Any) -> None:
        await self.send(update)

    async def ask_arbora(self, op: str, params: dict[str, Any]) -> dict[str, Any]:
        """One operation as the person, who has to be there for it."""
        agent = await self.present()
        answer: dict[str, Any] = await agent.connection.ask(op, params)
        return answer


def carried(agent: Any, session_id: str) -> CarriedTurn:
    """The turn that a session works on, or one that ends with its connection."""
    turn = getattr(agent._sessions.get(session_id), "turn", None)
    return turn or CarriedTurn(agent, session_id)


def _broke(asked: asyncio.Future[Any]) -> bool:
    """Whether the line went away, which is no answer of the client."""
    return not asked.cancelled() and isinstance(asked.exception(), ConnectionError)
