"""Works on the stored messages of the chats, one conversation at a time (R007.4 to R007.6).

A message goes through the same ``agents.run`` as every other door. This module has no
planner and no prompt of its own: it starts the run, tells its questions, and sends its
answer. Each step is on the record of the message before the next one begins, so another
process goes on where this one ended.

A conversation is one lane. Its messages are done in their order. A command that must not
wait, for example the stop of a run, has a lane of its own.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, replace
from itertools import chain, takewhile
from types import MappingProxyType
from typing import Any, Protocol

from .chat_links import ChatAccount, ChatLink, ChatLinks, LinkRefusal, LinkRefused
from .chat_text import (
    ENDS,
    UNLINKED,
    asked_for,
    command_of,
    is_at_once,
    parts_of,
    question_text,
    refusal_text,
)
from .chat_turns import ChatTurn, ChatTurns, Held, Origin, TurnEvent, TurnState
from .models import SendOutcome

__all__ = ["ChatDoor", "ChatRefused", "ChatRuns", "PersonGone"]

logger = logging.getLogger(__name__)

#: A run is looked at soon after its start, and seldom when it takes long.
_FIRST_LOOK_S, _LOOKS_LATER, _LAST_LOOK_S = 1.0, 1.5, 15.0
#: How long arbora waits after a fault, and how long at most.
_FIRST_REST_S, _LONGEST_REST_S = 1.0, 60.0
#: How often a part is offered to a platform that refuses it.
_OFFERS = 8
_ENDED = frozenset({"completed", "failed", "canceled", "rejected"})
_QUESTIONS = 100
#: A stop that comes right after its message waits until the run exists.
_STOP_LOOKS, _STOP_LOOK_S = 60, 0.5


class ChatRefused(RuntimeError):
    """An operation was refused. ``again`` says that the same request can work later."""

    def __init__(self, code: str, details: Mapping[str, Any], *, again: bool) -> None:
        self.code, self.details, self.again = code, details, again
        super().__init__(code)


class PersonGone(PermissionError):
    """The person of the link may not come in any more."""


class ChatDoor(Protocol):
    """What the host gives to the chats."""

    #: Whether people sign in. Without it the operator's list names who may write.
    signed_in: bool
    #: The public address of arbora's page; empty when the operator set none.
    page_origin: str

    async def person(self, link: ChatLink | None) -> Any:
        """The session of this person with the rights they hold now.

        Raises:
            PersonGone: they may not come in.
        """
        ...

    async def call(
        self, session: Any, op: str, params: Mapping[str, Any], key: str = ""
    ) -> Mapping[str, Any]:
        """One operation as this person.

        Raises:
            ChatRefused: the answer of arbora is a refusal.
        """
        ...

    async def read_files(self, session: Any, turn: ChatTurn, text: str) -> str:
        """The words of the message with its files as text."""
        ...

    def linked(self, link: ChatLink) -> AbstractAsyncContextManager[None]:
        """The entry of the audit around the making of ``link``."""
        ...

    async def bypass(self, session: Any, text: str) -> str | None:
        """The answer to a word about the approval bypass; ``None`` for other words."""
        ...

    async def status(self) -> str: ...


Send = Callable[[Origin, str], Awaitable[SendOutcome]]


@dataclass
class _Rest:
    """The time until the next try after a fault."""

    seconds: float = _FIRST_REST_S

    async def wait(self, sleep: Callable[[float], Awaitable[None]]) -> None:
        await sleep(self.seconds)
        self.seconds = min(self.seconds * 2, _LONGEST_REST_S)


def _message_of(task: Mapping[str, Any]) -> str:
    """The text of the answer in a task of the protocol."""
    said = _text_of((task.get("status") or {}).get("message") or {})
    made = (_text_of(artifact) for artifact in task.get("artifacts") or ())
    return said or "\n".join(filter(None, made))


def _text_of(said: Mapping[str, Any]) -> str:
    texts = (str(part.get("text") or "") for part in said.get("parts") or ())
    return "\n".join(filter(None, texts))


def _answer_of(task: Mapping[str, Any]) -> str:
    state = str((task.get("status") or {}).get("state"))
    about = (task.get("metadata") or {}).get("arbora") or {}
    text, note = _message_of(task), str(about.get("message") or "")
    if state != "completed":
        code = str(about.get("errorCode") or "FAILED")
        text = ENDS.get(code) or f"The run failed. {text or note or code}"
        note = ""
    return "\n\n".join(filter(None, (text, note)))


def _is_text(turn: ChatTurn) -> bool:
    """Whether it is a message for an agent that nobody works on yet."""
    return turn.state is TurnState.STORED and not command_of(turn.text)[0]


def _as_one(first: ChatTurn, later: Sequence[ChatTurn]) -> ChatTurn:
    """The first message with what the later ones say and bring."""
    every = (first, *later)
    return replace(
        first,
        text="\n".join(filter(None, (one.text for one in every))),
        files=tuple(chain.from_iterable(one.files for one in every)),
        also=tuple(one.key for one in later),
    )


class ChatRuns:
    """The worker of all chats of this process; it lives on the loop of the host."""

    def __init__(
        self,
        turns: ChatTurns,
        links: ChatLinks,
        door: ChatDoor,
        send: Send,
        *,
        burst_s: float,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._turns, self._links = turns, links
        self._door, self._send = door, send
        self._burst_s, self._sleep = burst_s, sleep
        self._platforms: set[str] = set()
        self._lanes: dict[str, asyncio.Task[None]] = {}
        #: The lanes that got a message while they worked.
        self._news: set[str] = set()

    # -- a message comes in -----------------------------------------------------------
    async def take(self, turn: ChatTurn, name: str = "") -> bool:
        """Store a message. When this returns, the platform may forget it.

        ``name`` is what the platform calls the sender. ``False`` says that the account
        belongs to nobody; then nothing is stored.
        """
        if await self._turns.read(turn.key) is not None:
            return True
        if is_at_once(turn.text):
            turn = replace(turn, chat=f"{turn.chat}!")
        admitted = await self._admitted(turn, name)
        if admitted is None:
            return False
        if await self._turns.store(admitted):
            self._wake(admitted)
        return True

    async def _admitted(self, turn: ChatTurn, name: str) -> ChatTurn | None:
        """The message with the link of its sender; ``None`` for an account of nobody."""
        if command_of(turn.text)[0] == "link":
            # The code itself is never stored, only the answer to it.
            answer = parts_of(await self._link_answer(turn, name))
            return turn.after(TurnEvent.ANSWERED, text="", parts=answer)
        if not self._door.signed_in:
            return turn
        link = await self._links.of(_account(turn))
        return None if link is None else replace(turn, link_id=link.link_id)

    async def _link_answer(self, turn: ChatTurn, name: str) -> str:
        if not self._door.signed_in:
            return "This arbora has no sign-in, so there is nobody to link."
        code = command_of(turn.text)[1]
        try:
            await self._links.redeem(_account(turn), name, code, self._door.linked)
        except LinkRefused as refused:
            return _NOT_LINKED[refused.reason]
        return (
            "This chat is connected to your arbora now. Write what you want to know or "
            "have done. /help shows the commands. You end the link in arbora's settings."
        )

    # -- the lanes ----------------------------------------------------------------------
    async def serve(self, platform: str) -> None:
        """This process receives from ``platform`` now: go on with what another one left."""
        self._platforms.add(platform)
        for held in await self._turns.open():
            self._wake(held.turn)

    async def leave(self, platform: str) -> None:
        """Another process receives from ``platform``, or nobody.

        The records say where the next one goes on.
        """
        self._platforms.discard(platform)
        lanes = [lane for lane in self._lanes.values() if lane.get_name() == platform]
        for lane in lanes:
            lane.cancel()
        await asyncio.gather(*lanes, return_exceptions=True)

    def _wake(self, turn: ChatTurn) -> None:
        platform = "" if turn.origin is None else turn.origin.platform
        if platform not in self._platforms:
            return
        if turn.chat in self._lanes:
            self._news.add(turn.chat)
            return
        task = asyncio.create_task(self._lane(turn.chat), name=platform)
        self._lanes[turn.chat] = task
        task.add_done_callback(lambda _done: self._closed(turn))

    def _closed(self, turn: ChatTurn) -> None:
        self._lanes.pop(turn.chat, None)
        if turn.chat in self._news:
            self._news.discard(turn.chat)
            self._wake(turn)

    async def _lane(self, chat: str) -> None:
        rest = _Rest()
        while True:
            try:
                waiting = [
                    one for one in await self._turns.open() if one.turn.chat == chat
                ]
                if not waiting:
                    return
                await self._work(waiting)
                rest = _Rest()
            except Exception:
                # Nothing is lost: the record says how far the message came.
                logger.warning("a message of a chat waits for a new try", exc_info=True)
                await rest.wait(self._sleep)

    async def _work(self, waiting: Sequence[Held]) -> None:
        """Do the oldest message of a conversation to its end."""
        held = waiting[0]
        if held.turn.state is TurnState.STORED:
            await self._begin(held)
        if held.turn.state is TurnState.RUNNING:
            await self._follow(held)
        if held.turn.state is TurnState.ANSWERING:
            await self._answer(held)

    async def _answers(self, held: Held, text: str) -> None:
        """Fix the answer; from now on only its parts are sent."""
        turn = held.turn.after(TurnEvent.ANSWERED, parts=parts_of(text), text="")
        await self._turns.change(held, turn)

    # -- the start ----------------------------------------------------------------------
    async def _session(self, turn: ChatTurn) -> Any:
        """The person of the message now; ``None`` when the link or the person is gone."""
        link = None
        if self._door.signed_in:
            link = await self._links.named(turn.link_id)
            if link is None:
                return None
        try:
            return await self._door.person(link)
        except PersonGone:
            return None

    async def _begin(self, held: Held) -> None:
        session = await self._session(held.turn)
        if session is None:
            await self._answers(held, UNLINKED)
            return
        about_bypass = await self._door.bypass(session, held.turn.text)
        if about_bypass is not None:
            await self._answers(held, about_bypass)
            return
        command, _rest = command_of(held.turn.text)
        if command in _COMMANDS:
            await self._answers(
                held, await _COMMANDS[command](self, held.turn, session)
            )
            return
        await self._with_the_burst(held)
        await self._start(held, session)

    async def _with_the_burst(self, held: Held) -> None:
        """Take in what the person wrote right after this message, as one request."""
        if held.turn.also or not self._burst_s:
            return
        await self._sleep(self._burst_s)
        chat, own = held.turn.chat, held.turn.key
        waiting = [
            one.turn for one in await self._turns.open() if one.turn.chat == chat
        ]
        later = takewhile(_is_text, (one for one in waiting if one.key != own))
        if together := tuple(later):
            await self._turns.change(held, _as_one(held.turn, together))

    async def _start(self, held: Held, session: Any) -> None:
        turn = held.turn
        try:
            text = await self._door.read_files(session, turn, turn.text)
            asked = asked_for(text)
            message = {
                "role": "user",
                "messageId": turn.key,
                "contextId": await self._turns.talk(turn.chat, turn.link_id),
                "parts": [{"kind": "text", "text": asked.text}],
            }
            params = {"message": message, "blocking": False, **asked.fields}
            started = await self._door.call(session, "agents.run", params, turn.key)
        except ChatRefused as refused:
            if refused.again:
                raise
            await self._forget_the_burst(held)
            await self._answers(held, refusal_text(refused.code, refused.details))
            return
        running = turn.after(
            TurnEvent.STARTED, task_id=str(started["id"]), text="", files=()
        )
        await self._turns.change(held, running)
        await self._forget_the_burst(held)

    async def _forget_the_burst(self, held: Held) -> None:
        """The messages that went into this one have their answer with it."""
        for key in held.turn.also:
            one = await self._turns.read(key)
            if one is not None and one.turn.state is TurnState.STORED:
                one.turn = one.turn.after(TurnEvent.ANSWERED).after(TurnEvent.SENT)
                await self._turns.finish(one)

    # -- the run ------------------------------------------------------------------------
    async def _follow(self, held: Held) -> None:
        """Look at the run until it ends, and tell each of its questions once."""
        look_s = _FIRST_LOOK_S
        await self._forget_the_burst(held)
        while True:
            session = await self._session(held.turn)
            if session is None:
                await self._answers(held, ENDS["UNLINKED"])
                return
            asked = {"task_id": held.turn.task_id, "view": "protocol"}
            try:
                task = await self._door.call(session, "agents.tasks.get", asked)
            except ChatRefused as refused:
                if refused.again:
                    raise
                await self._answers(held, f"The run can not be read: {refused.code}")
                return
            if (task.get("status") or {}).get("state") in _ENDED:
                await self._answers(held, _answer_of(task))
                return
            await self._tell_questions(held, session, task)
            await self._sleep(look_s)
            look_s = min(look_s * _LOOKS_LATER, _LAST_LOOK_S)

    async def _tell_questions(
        self, held: Held, session: Any, task: Mapping[str, Any]
    ) -> None:
        for item in await self._questions_of(session, task):
            if item["approval_id"] in held.turn.told:
                continue
            # The record comes first, so a question is told once, or not at all when this
            # process ends right here. The page shows it in both cases.
            told = replace(held.turn, told=(*held.turn.told, item["approval_id"]))
            await self._turns.change(held, told)
            await self._offer(held.turn, question_text(item, self._door.page_origin))

    async def _questions_of(
        self, session: Any, task: Mapping[str, Any]
    ) -> list[Mapping[str, Any]]:
        """What waits for the person in this run and in the runs below it."""
        page = {"state": "pending", "limit": _QUESTIONS}
        try:
            found = await self._door.call(session, "approvals.list", page)
        except ChatRefused as refused:
            if refused.again:
                raise
            # Without the right to read approvals the run itself names its questions.
            return _named_by(task)
        own = _runs_of(task)
        return [item for item in found["items"] if _askers(item) & own]

    # -- the answer ---------------------------------------------------------------------
    async def _offer(self, turn: ChatTurn, text: str) -> SendOutcome:
        """Send one text; a platform that refuses it gets it a few times more."""
        rest, became, origin = _Rest(), SendOutcome.CLOSED, turn.origin
        if origin is None:
            return became
        for _offer in range(_OFFERS):
            became = await self._send(origin, text)
            if became is not SendOutcome.REFUSED:
                return became
            await rest.wait(self._sleep)
        return became

    async def _answer(self, held: Held) -> None:
        """Send the parts that are missing, in their order, and close the message."""
        if held.turn.sending:
            await self._leave_out(held)
        while held.turn.sent < len(held.turn.parts):
            turn = held.turn
            await self._turns.change(held, replace(turn, sending=True))
            became = await self._offer(turn, turn.parts[turn.sent])
            if became is SendOutcome.UNKNOWN:
                await self._leave_out(held)
            elif became is SendOutcome.ARRIVED:
                await self._turns.change(
                    held, replace(turn, sent=turn.sent + 1, sending=False)
                )
            else:
                logger.warning(
                    "a chat took no part of an answer: %d of %d arrived",
                    turn.sent,
                    len(turn.parts),
                )
                break
        held.turn = held.turn.after(TurnEvent.SENT)
        await self._turns.finish(held)

    async def _leave_out(self, held: Held) -> None:
        """Say that nobody knows whether a part arrived, instead of sending it again."""
        turn = held.turn
        number, count = turn.sent + 1, len(turn.parts)
        said = turn.parts[turn.sent] == _doubt(number - 1)
        # The doubt about a doubt is not told; that would never end.
        more = () if said else (_doubt(number),)
        rest = (*turn.parts[:number], *more, *turn.parts[number:count])
        await self._turns.change(
            held, replace(turn, parts=rest, sent=number, sending=False)
        )

    # -- commands -----------------------------------------------------------------------
    async def _help(self, turn: ChatTurn, session: Any) -> str:
        from .commands import HELP

        return HELP

    async def _status(self, turn: ChatTurn, session: Any) -> str:
        working, _begins = await self._working(turn)
        now = "A run is at work." if working else "Nothing is at work."
        return f"{now}\n{await self._door.status()}"

    async def _new(self, turn: ChatTurn, session: Any) -> str:
        await self._turns.new_talk(turn.chat, turn.key)
        return "A new conversation begins. I do not use what we said before."

    async def _working(self, turn: ChatTurn) -> tuple[Held | None, bool]:
        """The message whose run is at work, and whether another one has no run yet.

        Both come from one read, for a run can begin between two of them.
        """
        chat = turn.chat.removesuffix("!")
        own = [one for one in await self._turns.open() if one.turn.chat == chat]
        states = {one.turn.state: one for one in own}
        return states.get(TurnState.RUNNING), TurnState.STORED in states

    async def _stop(self, turn: ChatTurn, session: Any) -> str:
        working, begins = await self._working(turn)
        for _look in range(_STOP_LOOKS):
            if working is not None or not begins:
                break
            await self._sleep(_STOP_LOOK_S)
            working, begins = await self._working(turn)
        if working is None:
            return "Nothing is at work."
        asked = {"task_id": working.turn.task_id}
        try:
            await self._door.call(session, "agents.tasks.cancel", asked, turn.key)
        except ChatRefused as refused:
            if refused.again:
                raise
            return f"The run was not stopped: {refused.code}"
        return "The run is being stopped."


def _doubt(number: int) -> str:
    return f"[Nobody knows whether part {number} of this answer arrived.]"


def _account(turn: ChatTurn) -> ChatAccount:
    if turn.origin is None:
        raise ValueError("a message without a sender")
    return ChatAccount(turn.origin.platform, turn.origin.user_id)


def _askers(item: Mapping[str, Any]) -> set[str | None]:
    asked_by = item.get("asked_by") or {}
    return {asked_by.get("run_item"), asked_by.get("above_run")}


def _named_by(task: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    about = (task.get("metadata") or {}).get("arbora") or {}
    asked = [one for one in about.get("openQuestions") or () if one["state"] == "open"]
    return [{**one, "action_class": one.get("tool")} for one in asked]


def _runs_of(task: Mapping[str, Any]) -> set[str | None]:
    """The run of a task and the runs of its steps, by every name that they have."""
    about = (task.get("metadata") or {}).get("arbora") or {}
    steps = (about.get("graph") or {}).get("steps") or ()
    runs = {about.get("runId"), *(step.get("run_id") for step in steps)} - {None}
    items = {about.get("workItemId"), task.get("id")} - {None}
    return runs | items


_NOT_LINKED: Mapping[LinkRefusal, str] = MappingProxyType(
    {
        LinkRefusal.UNKNOWN_CODE: "This code is not valid. Ask for a new one in arbora.",
        LinkRefusal.TOO_MANY_TRIES: "Too many wrong codes. Try again in an hour.",
        LinkRefusal.ALREADY_LINKED: "This chat is connected already. End that link in "
        "arbora first.",
    }
)
Command = Callable[[ChatRuns, ChatTurn, Any], Awaitable[str]]
_COMMANDS: Mapping[str, Command] = MappingProxyType(
    {
        "help": ChatRuns._help,
        "new": ChatRuns._new,
        "status": ChatRuns._status,
        "stop": ChatRuns._stop,
    }
)
