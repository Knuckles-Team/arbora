"""The messages of a chat that arbora works on, stored before anything else.

One record is one message (ARBORA-MESSAGING-R007.4). Its key is made of the platform, the
chat and the message, so the same message twice is one record, one run and one answer. The
platform hears that a message arrived only after it is stored.

A record keeps the text only until its run has it, and the address of the chat only until
the last part of the answer was sent. After that it says that there was such a message, and
which run did it.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from arbora.core.process_kv import ProcessKv

__all__ = [
    "TURNS_NAMESPACE",
    "TURN_EDGES",
    "ChatTurn",
    "ChatTurns",
    "Held",
    "IllegalTurn",
    "Origin",
    "TurnEvent",
    "TurnState",
    "key_of",
    "transition",
]

TURNS_NAMESPACE = "messaging.turns"
#: How long arbora remembers a message that is done. No platform delivers one again later.
_REMEMBERED_MS = 7 * 24 * 3600 * 1000
#: How many old records one new message clears, so the store never grows without an end.
_CLEARED = 8
_PAGE = 200


class TurnState(StrEnum):
    """Where arbora is with one message."""

    STORED = "stored"
    #: Its run exists.
    RUNNING = "running"
    #: The answer is fixed, and its parts are on their way.
    ANSWERING = "answering"
    DONE = "done"


class TurnEvent(StrEnum):
    STARTED = "started"
    ANSWERED = "answered"
    SENT = "sent"


_S, _E = TurnState, TurnEvent
TURN_EDGES: Mapping[tuple[TurnState, TurnEvent], TurnState] = MappingProxyType(
    {
        (_S.STORED, _E.STARTED): _S.RUNNING,
        #: A command, or a start that was refused, needs no run.
        (_S.STORED, _E.ANSWERED): _S.ANSWERING,
        (_S.RUNNING, _E.ANSWERED): _S.ANSWERING,
        (_S.ANSWERING, _E.SENT): _S.DONE,
    }
)


class IllegalTurn(RuntimeError):
    """The message is not where this step begins."""

    code = "CHAT_TURN_TRANSITION_ILLEGAL"

    def __init__(self, state: TurnState, event: TurnEvent) -> None:
        self.state, self.event = state, event
        super().__init__(f"{self.code}: state {state.value}, event {event.value}")


def transition(state: TurnState, event: TurnEvent) -> TurnState:
    """The one function that decides a move."""
    try:
        return TURN_EDGES[(state, event)]
    except KeyError:
        raise IllegalTurn(state, event) from None


@dataclass(frozen=True, slots=True)
class Origin:
    """Where a message came from, and where its answer goes."""

    platform: str
    channel_id: str
    user_id: str
    thread_id: str = ""

    def chat(self) -> str:
        """The name of this conversation, without the ids of the platform."""
        return _digest(self.platform, self.channel_id, self.user_id, self.thread_id)


@dataclass(frozen=True, slots=True)
class ChatTurn:
    """One message, or several that a person wrote right after each other."""

    key: str
    #: The conversation that it belongs to.
    chat: str
    at_ms: int
    state: TurnState = TurnState.STORED
    #: The link of the sender when the message came; empty without sign-in.
    link_id: str = ""
    origin: Origin | None = None
    message_id: str = ""
    text: str = ""
    #: The files by the handles of the platform. Their content is never stored here.
    files: tuple[Mapping[str, Any], ...] = ()
    #: Later messages that this one answers too.
    also: tuple[str, ...] = ()
    task_id: str = ""
    #: The questions that the person was told about.
    told: tuple[str, ...] = ()
    parts: tuple[str, ...] = ()
    sent: int = 0
    #: Whether part number ``sent`` was handed to the platform and nobody knows more.
    sending: bool = False
    done_at_ms: int = 0

    def after(self, event: TurnEvent, **changes: Any) -> ChatTurn:
        return replace(self, state=transition(self.state, event), **changes)

    def forgotten(self) -> ChatTurn:
        """What stays of a message that is done."""
        return ChatTurn(
            self.key,
            "",
            self.at_ms,
            state=self.state,
            task_id=self.task_id,
            done_at_ms=self.done_at_ms,
        )

    @classmethod
    def of_record(cls, kept: Mapping[str, Any]) -> ChatTurn:
        origin = kept["origin"]
        lists = {name: tuple(kept[name]) for name in ("files", "also", "told", "parts")}
        return cls(
            **{
                **kept,
                **lists,
                "state": TurnState(kept["state"]),
                "origin": None if origin is None else Origin(**origin),
            }
        )


def _digest(*parts: str) -> str:
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()


def key_of(origin: Origin, message_id: str) -> str:
    return _digest(origin.platform, origin.channel_id, message_id)


@dataclass
class Held:
    """A turn with the version in which it was read or written last."""

    turn: ChatTurn
    version: int = field(default=0)


class ChatTurns:
    """The messages in the engine, written by arbora's own process only."""

    def __init__(
        self, engine_of: Callable[[], Any], *, clock: Callable[[], float] = time.time
    ) -> None:
        self._records = ProcessKv(engine_of, TURNS_NAMESPACE)
        self._clock = clock

    def _now_ms(self) -> int:
        return int(self._clock() * 1000)

    async def store(self, turn: ChatTurn) -> bool:
        """Keep a new message; ``False`` when it was here before."""
        await self._clear()
        # The mark of an open message comes first. One without a message means nothing.
        await self._records.cas(f"open:{turn.key}", 0, {"at_ms": turn.at_ms})
        if await self._records.cas(f"turn:{turn.key}", 0, asdict(turn)):
            return True
        kept = await self.read(turn.key)
        if kept is not None and kept.turn.state is TurnState.DONE:
            await self._records.drop(f"open:{turn.key}")
        return False

    async def read(self, key: str) -> Held | None:
        found = await self._records.get(f"turn:{key}")
        return None if found is None else Held(ChatTurn.of_record(found[0]), found[1])

    async def open(self) -> list[Held]:
        """Every message that is not done, the oldest first."""
        keys = [key async for key, _at, _version in self._records.under("open:", _PAGE)]
        held = [await self.read(key.removeprefix("open:")) for key in keys]
        found = [one for one in held if one and one.turn.state is not TurnState.DONE]
        return sorted(found, key=lambda one: (one.turn.at_ms, one.turn.message_id))

    async def change(self, held: Held, turn: ChatTurn) -> None:
        """Write ``turn`` over what was read.

        Raises:
            RuntimeError: another process works on this message.
        """
        version = await self._records.swap(
            f"turn:{turn.key}", held.version, asdict(turn)
        )
        if version is None:
            raise RuntimeError("another process works on this message")
        held.turn, held.version = turn, version

    async def talk(self, chat: str, link_id: str) -> str:
        """The name of the conversation that this chat has now, for its present person."""
        found = await self._records.get(f"talk:{chat}")
        begun = "" if found is None else found[0]["begun"]
        return f"chat-{_digest(chat, link_id, begun)}"

    async def new_talk(self, chat: str, key: str) -> None:
        """A new conversation begins with the message ``key``."""
        found = await self._records.get(f"talk:{chat}")
        version = 0 if found is None else found[1]
        if not await self._records.cas(f"talk:{chat}", version, {"begun": key}):
            raise RuntimeError("another process works on this chat")

    async def finish(self, held: Held) -> None:
        """Forget what was said, and keep that it was done."""
        done_ms = self._now_ms()
        done = replace(held.turn, done_at_ms=done_ms).forgotten()
        await self.change(held, done)
        await self._records.cas(f"done:{done_ms:013}:{done.key}", 0, {})
        await self._records.drop(f"open:{done.key}")

    async def _clear(self) -> None:
        """Forget the oldest messages that no platform delivers again."""
        until = f"done:{self._now_ms() - _REMEMBERED_MS:013}"
        for key, version in await self._records.first(_CLEARED, "done:"):
            if key >= until:
                return
            await self._records.drop(f"turn:{key.rpartition(':')[2]}")
            await self._records.remove(key, version)
