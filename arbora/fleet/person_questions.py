"""The questions that arbora asks a connector as the person who asks (ARBORA-FLEET-R021.5).

Such a connector may answer each person differently, so its lists are never kept. This
module bounds what that costs: the same question of the same person is asked once at a
time, each person and each connector has few places, and a question ends with the last
request that waits for it.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from arbora.security.actor_context import ActorType
from arbora.security.session import current_session

__all__ = ["LIVE_QUESTION_S", "PersonQuestions", "Told", "refuse_unanswered"]

#: One connector's time for an answer. It is shorter than the time of a whole page, so a
#: connector that hangs gives its place to the next one.
LIVE_QUESTION_S = 3.0
#: The time of one request for one answer, the wait for a place included.
WHOLE_QUESTION_S = 5.0
#: How long an outcome stands in for a new question, where only the outcome is needed.
TOLD_S = 60.0
#: More outcomes than this are not kept; the oldest goes first.
MAX_TOLD = 4096
#: Running questions of one person, to one connector, and in all.
OF_A_PERSON, TO_A_CONNECTOR, IN_ALL = 8, 4, 24
#: Of these, what all sessions of one person together ask one connector.
OF_A_PERSON_TO_ONE = 2

Question = Callable[[], Awaitable[dict[str, Any]]]


#: The field of an answer that says which account is missing.
SIGN_IN = "sign_in"


@dataclass(frozen=True, slots=True)
class Told:
    """What stays of an answer for a minute: no list, no text."""

    at: float
    tools: int
    error: str | None
    #: The effect that each tool declared to this person, while it counts.
    effects: Mapping[str, str]
    #: The address and the release that gave the answer.
    of: tuple[Any, ...]
    #: The code of the refusal and its sentence, when an account of the person is missing.
    sign_in: tuple[str, str] | None = None
    #: What an administrator can confirm of the answer; digests and effects, no text.
    open: Mapping[str, Any] = MappingProxyType({})


@dataclass(frozen=True, slots=True)
class _Asker:
    person: tuple[str, str]
    #: The rights of the session: another session of the person may see other lists.
    rights: tuple[str, str, frozenset[str]]


def _asker() -> _Asker | None:
    """Who asks now; ``None`` for arbora itself, whose start has its own bounds."""
    session = current_session()
    actor = session.actor if session is not None else None
    if session is None or actor is None or actor.own_process:
        return None
    if actor.actor_type is ActorType.SYSTEM:
        return None
    rights = (actor.client, actor.session_ref or "", frozenset(session.scopes))
    return _Asker((session.tenant, actor.actor_id), rights)


class _Places:
    """A few places for each name; a name without a user takes no memory."""

    def __init__(self, each: int) -> None:
        self._each = each
        self._used: dict[Any, tuple[asyncio.Semaphore, list[None]]] = {}

    @contextlib.asynccontextmanager
    async def one_of(self, name: Any) -> AsyncIterator[None]:
        places, users = self._used.setdefault(name, (asyncio.Semaphore(self._each), []))
        users.append(None)
        try:
            async with places:
                yield
        finally:
            users.pop()
            if not users:
                self._used.pop(name, None)


@dataclass(slots=True)
class _Running:
    task: asyncio.Task[dict[str, Any]]
    waiting: int = 0


async def noting_a_sign_in(
    server: str, probe: Callable[[], Awaitable[Any]], needed: dict[str, Any]
) -> Any:
    """Run ``probe``; when the person's account ends it, ``needed`` says so."""
    from arbora.fleet.child_outcome import followed
    from arbora.fleet.child_resilience import _exc_leaves
    from arbora.fleet.connected_account import missing_sign_in

    with followed() as call:
        try:
            return await probe()
        except Exception as exc:
            said = missing_sign_in(server, _exc_leaves(exc), call)
            needed.update({} if said is None else {SIGN_IN: said})
            raise


def refuse_unanswered(
    server: str, tool: str, told: Mapping[str, Any] | None, *, listed: bool
) -> None:
    """Say why a tool can not be found now, to somebody who could use its server.

    Raises:
        FleetRefusal: the person has to connect the account, or the server of a ``listed``
            tool gave them no answer; then the same call can work later.
    """
    from arbora.api.errors import FleetRefusal

    said = (told or {}).get(server) or {}
    if SIGN_IN in said:
        raise FleetRefusal(said[SIGN_IN], server, tool, detail=said["error"])
    if listed and said.get("error"):
        raise FleetRefusal(
            "UNAVAILABLE", server, tool, retryable=True, detail=str(said["error"])
        )


def _to_confirm(server: str, info: Mapping[str, Any]) -> Mapping[str, Any]:
    from arbora.fleet.server_report import what_to_confirm

    return what_to_confirm(server, info)


class PersonQuestions:
    """The running questions and the last outcomes, per person and connector."""

    def __init__(
        self,
        tasks: set[asyncio.Task[Any]],
        effects_of: Callable[[str, Mapping[str, Any]], Mapping[str, str]],
        present: Callable[[str], tuple[Any, ...]] = lambda _server: (None,),
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        #: The tasks that end with the multiplexer.
        self._tasks = tasks
        self._effects_of = effects_of
        #: The address and the release of a connector now.
        self._present = present
        self._clock = clock
        self._running: dict[tuple[_Asker, str, bool], _Running] = {}
        self._told: OrderedDict[tuple[_Asker, str], Told] = OrderedDict()
        self._of_person_to_one = _Places(OF_A_PERSON_TO_ONE)
        self._of_person = _Places(OF_A_PERSON)
        self._to_connector = _Places(TO_A_CONNECTOR)
        self._in_all = _Places(IN_ALL)

    async def ask(
        self, server: str, question: Question, *, force: bool = False
    ) -> dict[str, Any]:
        """The connector's answer to this person; a running question is joined."""
        asker = _asker()
        if asker is None:
            return await question()
        key = (asker, server, force)
        running = self._running.get(key)
        if running is None:
            running = self._running[key] = self._start(asker, server, question)
        running.waiting += 1
        limit = None if force else WHOLE_QUESTION_S
        try:
            return await asyncio.wait_for(asyncio.shield(running.task), limit)
        except TimeoutError:
            info = {"tools": [], "error": f"timeout after {WHOLE_QUESTION_S:g}s"}
            self._note(asker, server, info, self._present(server)[0])
            return info
        finally:
            running.waiting -= 1
            if not running.waiting:
                self._end(key, running)

    async def outcome(self, server: str, question: Question) -> Told | None:
        """What came of the last question within a minute, else of a new one.

        So a change that a connector makes without a new release is seen after a minute.
        Another address or another release ends the minute at once. A missing account
        counts for no minute: the person connects it and calls again.
        """
        asker = _asker()
        if asker is None:
            return None
        told = self._told.get((asker, server))
        if told is None or not self._counts(server, told):
            await self.ask(server, question)
            told = self._told.get((asker, server))
        return told

    def _counts(self, server: str, told: Told) -> bool:
        recent = self._clock() - told.at < TOLD_S
        same = told.of == self._present(server)
        return all((recent, same, told.sign_in is None))

    def _start(self, asker: _Asker, server: str, question: Question) -> _Running:
        async def run() -> dict[str, Any]:
            async with (
                self._of_person_to_one.one_of((asker.person, server)),
                self._of_person.one_of(asker.person),
                self._to_connector.one_of(server),
                self._in_all.one_of(""),
            ):
                address = self._present(server)[0]
                info = await question()
            self._note(asker, server, info, address)
            return info

        task = asyncio.create_task(run())
        self._tasks.add(task)
        task.add_done_callback(self._ended)
        return _Running(task)

    def _ended(self, task: asyncio.Task[Any]) -> None:
        self._tasks.discard(task)
        if not task.cancelled():
            task.exception()  # who waited has it; nobody else needs it

    def _end(self, key: tuple[_Asker, str, bool], running: _Running) -> None:
        """Nobody waits any more: nothing goes on in the name of the person."""
        running.task.cancel()
        if self._running.get(key) is running:
            del self._running[key]

    def _note(
        self, asker: _Asker, server: str, info: Mapping[str, Any], address: Any
    ) -> None:
        now = self._clock()
        error = info.get("error")
        tools = int(info.get("tool_count", len(info.get("tools") or ())))
        effects = {} if error else self._effects_of(server, info)
        self._told.pop((asker, server), None)
        self._told[asker, server] = Told(
            now,
            tools,
            error,
            effects,
            (address, *self._present(server)[1:]),
            info.get(SIGN_IN),
            _to_confirm(server, info),
        )
        oldest = next(iter(self._told.values()))
        while len(self._told) > MAX_TOLD or now - oldest.at >= TOLD_S:
            self._told.popitem(last=False)
            oldest = next(iter(self._told.values()))
