"""The sessions of a person in their folders, read from the runs of that person.

There is no second store: a session is the runs of one conversation, and its folder label
stands on their items. Every read names the owner that the verified session gives, so the
session of somebody else is like one that does not exist (ARBORA-ACP-R001.11.5).
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol

from arbora.a2a.kept_steps import KeptStep, read_steps
from arbora.a2a.model_choice import MODEL_KEY
from arbora.api.domain.agent_host.open_models import models_for
from arbora.folder_runs import FOLDER_KEY, SECRETS_KEY, SESSION_KEY
from arbora.run_records import read_run_records
from arbora.security.session import use_session
from arbora.work_items import RUN_ITEM

from .effect_book import EFFECT_KIND, reads_secrets, states_of

if TYPE_CHECKING:
    from .carried_turn import CarriedTurn

__all__ = [
    "CallerSessions",
    "FolderSessions",
    "Holder",
    "SessionElsewhere",
    "SessionStopping",
    "SessionUnknown",
    "Stop",
    "Stored",
]

_PAGE = 100
#: The engine looks through its rows a page at a time, and a page can be empty.
_MAX_PAGES = 256
_SHOWN = 100
_TITLE = 80
_MAX_EFFECTS = 5_000


#: The states of an item whose run has ended.
_ENDED = frozenset({"succeeded", "failed", "cancelled", "dead_letter"})
#: How long the end of a run that was stopped is waited for, and how often it is looked at.
_ENDS_IN_S, _LOOK_S = 10.0, 0.2
#: Ends one run of the person, by the id of its task.
Stop = Callable[[str], Awaitable[None]]


@dataclass(frozen=True)
class PastTurn:
    """What the person asked, what the run did in the folder, and what it answered."""

    asked: str
    answer: str
    steps: Sequence[KeptStep] = ()
    #: Whether steps are missing: there was no room for them, or they can not be read.
    lacks_steps: bool = False
    #: The state of its run.
    ended: str = "succeeded"

    @property
    def size(self) -> int:
        texts = [self.asked, self.answer]
        texts += [
            part for one in self.steps for part in (one.before, one.args, one.result)
        ]
        return sum(len(text.encode()) for text in texts)


class SessionUnknown(LookupError):
    """No session of this person has this id."""


class SessionElsewhere(RuntimeError):
    """Another connection of the same person holds the session."""

    reason = "session_open_elsewhere"


class SessionStopping(SessionElsewhere):
    """The run in another process was told to stop; the client asks again after its end."""

    reason = "session_is_ending"


class Holder(Protocol):
    """A connection that can hold the client side of a session."""

    async def let_go(self, session_id: str) -> None:
        """End the turn of the session here and forget it."""

    def turn_of(self, session_id: str) -> CarriedTurn | None:
        """The turn that works in the session, when there is one."""


@dataclass(frozen=True)
class Stored:
    """One session as its runs tell it."""

    id: str
    label: str
    items: Sequence[Mapping[str, Any]]

    @property
    def title(self) -> str:
        said = str(self.items[0]["metadata"].get("description") or "").split()
        words = " ".join(said)
        return words if len(words) <= _TITLE else f"{words[:_TITLE]}..."

    @property
    def updated_at(self) -> str:
        moment = max(_changed(item) for item in self.items) / 1000
        return datetime.fromtimestamp(moment, UTC).isoformat()

    @property
    def model(self) -> str:
        """The model that the person chose for the last turn; empty for arbora's choice."""
        return str(self.items[-1]["metadata"].get(MODEL_KEY) or "")

    def before(self, item_id: str) -> Stored:
        """The session without the turn that works now."""
        ended = [one for one in self.items if one["work_item_id"] != item_id]
        return replace(self, items=ended)


#: The one connection of each open session with its loop, by the owner and the session.
Holders = dict[tuple[str, str], tuple[Holder, asyncio.AbstractEventLoop]]


async def _ask_to_let_go(
    held: tuple[Holder, asyncio.AbstractEventLoop], session_id: str
) -> None:
    """Each listener has a loop of its own, and a connection ends in its own one."""
    holder, loop = held
    if loop is asyncio.get_running_loop():
        await holder.let_go(session_id)
    elif loop.is_running():
        asked = asyncio.run_coroutine_threadsafe(holder.let_go(session_id), loop)
        await asyncio.wrap_future(asked)


def _changed(item: Mapping[str, Any]) -> int:
    return int(item.get("updated_at_ms") or 0)


def _that_fits(turn: PastTurn, room: int) -> PastTurn:
    """The turn, without its steps when only its two texts have room."""
    if turn.size <= room:
        return turn
    return replace(turn, steps=(), lacks_steps=bool(turn.steps))


def _began(item: Mapping[str, Any]) -> int:
    return int(item.get("created_at_ms") or _changed(item))


def _sessions(items: Sequence[Mapping[str, Any]]) -> list[Stored]:
    """The items by session; in each the first turn first, and the newest session first."""
    held: dict[str, list[Mapping[str, Any]]] = {}
    for item in items:
        name = item["metadata"].get(SESSION_KEY)
        if name:
            held.setdefault(str(name), []).append(item)
    found = []
    for name, turns in held.items():
        turns.sort(key=_began)
        found.append(Stored(name, str(turns[-1]["metadata"][FOLDER_KEY]), turns))
    return sorted(found, key=lambda one: one.updated_at, reverse=True)


class FolderSessions:
    """Lists, loads and deletes the sessions of the caller, and knows who holds one."""

    def __init__(self, authority: Any, holders: Holders | None = None) -> None:
        """``holders`` is one table for all listeners of the process."""
        self._authority = authority
        self._holders: Holders = {} if holders is None else holders

    def _owner(self, session: Any) -> str:
        return str(self._authority._owner_ref(session))

    def _pages(self, session: Any, match: Mapping[str, str]) -> Iterator[Any]:
        works = self._authority._engine()[1].work_items
        cursor = None
        for _ in range(_MAX_PAGES):
            page = works.list(
                tenant=session.tenant,
                kind="orchestrator_task",
                metadata_match={"a2a_owner_ref": self._owner(session), **match},
                cursor=cursor,
                limit=_PAGE,
            )
            yield from page["items"]
            cursor = page.get("next_cursor")
            if cursor is None:
                return

    def _owned(self, session: Any, match: Mapping[str, str]) -> list[Mapping[str, Any]]:
        """The items that the engine found, checked once more against their owner."""
        owner = self._owner(session)
        found = list(self._pages(session, match))
        return [item for item in found if self._authority._owned(item, owner)]

    async def listed(self, session: Any, folder: str | None) -> list[Stored]:
        """The newest sessions of the caller, of one folder when it is named."""
        match = {"host_transport_protocol": "acp"}
        if folder is not None:
            match[FOLDER_KEY] = folder
        items = await asyncio.to_thread(self._owned, session, match)
        return _sessions(items)[:_SHOWN]

    async def stored(self, session: Any, session_id: str) -> Stored:
        items = await asyncio.to_thread(self._owned, session, {SESSION_KEY: session_id})
        for one in _sessions(items):
            return one
        raise SessionUnknown(session_id)

    async def free(self, session: Any, session_id: str, stop: Stop | None) -> None:
        """Return once no run of the session works, or refuse (ARBORA-ACP-R001.11.6).

        A run that nobody holds here is the work of another process, or was left behind by
        one. Two runs of one conversation would do its work twice. ``stop`` ends that run
        for a person who takes the session over. That process hears of it when it renews
        its hold on the run, which can take longer than one request may.
        """
        refusal = SessionElsewhere if stop is None else SessionStopping
        until = time.monotonic() + _ENDS_IN_S
        while open_run := await asyncio.to_thread(self._open_run, session, session_id):
            if time.monotonic() > until:
                raise refusal(session_id)
            if stop is not None:
                await stop(open_run)
                stop = None
            await asyncio.sleep(_LOOK_S)

    def _open_run(self, session: Any, session_id: str) -> str | None:
        """The run of the session that has not ended, by the id of its task."""
        for item in self._owned(session, {SESSION_KEY: session_id}):
            if item["status"] not in _ENDED:
                return str(item["work_item_id"]).removeprefix(RUN_ITEM)
        return None

    async def turns(self, stored: Stored, most: int) -> tuple[list[PastTurn], int]:
        """The newest turns that fit in ``most`` bytes, and how many are left out."""
        told: list[PastTurn] = []
        for item in reversed(stored.items):
            turn = _that_fits(await self._turn(item), most)
            most -= turn.size
            if most < 0:
                break
            told.append(turn)
        return told[::-1], len(stored.items) - len(told)

    def model(self, session: Any, stored: Stored) -> dict[str, Any]:
        """The model of the conversation, or those to choose from when it is gone."""
        if not (named := stored.model):
            return {}
        allowed = models_for(session, self._authority._config)
        if named in allowed:
            return {"model": named}
        return {"modelGone": named, "allowed": sorted(allowed)}

    async def _turn(self, item: Mapping[str, Any]) -> PastTurn:
        asked = str(item["metadata"].get("description") or "")
        steps, whole = await read_steps(self._authority.events, item)
        answer, ended = await self._answer(item), str(item["status"])
        return PastTurn(asked, answer, steps, lacks_steps=not whole, ended=ended)

    async def _answer(self, item: Mapping[str, Any]) -> str:
        name = str(item["work_item_id"]).removeprefix(RUN_ITEM)
        task = await self._authority.get(name)
        parts = [part for one in (task and task.artifacts) or () for part in one.parts]
        return "\n".join(part.text for part in parts if part.text)

    async def effects(self, stored: Stored) -> tuple[list[dict[str, str]], bool]:
        """What became of each effect of the last turn (ARBORA-ACP-R001.11.6).

        Also whether a file with secrets was read in the session, in this turn or before.
        """
        from arbora.work_items import run_id_of

        last = stored.items[-1]
        engine = self._authority._engine()[0]
        rows, _reader = await asyncio.to_thread(
            read_run_records,
            engine,
            last,
            f"e.event_type = '{EFFECT_KIND}'",
            "e.payload AS payload LIMIT $limit",
            {"run_id": run_id_of(last), "limit": _MAX_EFFECTS},
        )
        if rows is None:
            raise RuntimeError("the engine has no answer about the effects of a run")
        payloads = [str(row["payload"]) for row in rows]
        return states_of(payloads), _read_secrets(last, payloads)

    async def delete(self, session: Any, session_id: str) -> None:
        """Take the session and its folder label off every run of it."""
        from arbora.work_items import cas_work_item_metadata

        stored = await self.stored(session, session_id)
        engine = self._authority._engine()[1]
        for item in stored.items:
            gone = (SESSION_KEY, FOLDER_KEY, SECRETS_KEY)
            left = {k: v for k, v in item["metadata"].items() if k not in gone}
            if not await asyncio.to_thread(
                cas_work_item_metadata, engine, item, metadata=left
            ):
                raise RuntimeError("the session changed while it was deleted")

    async def hold(
        self, session: Any, session_id: str, holder: Holder, *, take: bool
    ) -> None:
        """Make ``holder`` the one connection of the session (ARBORA-ACP-R001.11.6)."""
        key = self._owner(session), session_id
        before = self._holders.get(key)
        if before is not None and before[0] is not holder:
            if not take:
                raise SessionElsewhere(session_id)
            await _ask_to_let_go(before, session_id)
            if self._holders.get(key) not in (None, before):
                raise SessionElsewhere(session_id)
        self._holders[key] = holder, asyncio.get_running_loop()

    def turn(self, session: Any, session_id: str) -> CarriedTurn | None:
        """The turn that works in the session, when this loop can carry it on."""
        held = self._holders.get((self._owner(session), session_id))
        if held is None or held[1] is not asyncio.get_running_loop():
            return None
        return held[0].turn_of(session_id)

    def hand_over(self, session_id: str, before: Holder, holder: Holder) -> None:
        """Make ``holder`` the holder of a session that ``before`` holds."""
        for key, held in tuple(self._holders.items()):
            if key[1] == session_id and held[0] is before:
                self._holders[key] = holder, held[1]

    def let_go(self, session_id: str, holder: Holder) -> None:
        """Free a session; a caller whose rights have ended can still do this."""
        for key, held in tuple(self._holders.items()):
            if key[1] == session_id and held[0] is holder:
                del self._holders[key]


def _read_secrets(last: Mapping[str, Any], payloads: list[str]) -> bool:
    """Whether the last run, or one before it, read a file with secrets."""
    return SECRETS_KEY in last["metadata"] or any(map(reads_secrets, payloads))


@dataclass(frozen=True)
class CallerSessions:
    """The sessions of the person behind one connection, with their rights of now."""

    sessions: FolderSessions
    caller: Callable[[], Any]

    async def listed(self, folder: str | None) -> list[Stored]:
        with use_session(session := self.caller()):
            return await self.sessions.listed(session, folder)

    async def stored(self, session_id: str) -> Stored:
        with use_session(session := self.caller()):
            return await self.sessions.stored(session, session_id)

    async def free(self, session_id: str, stop: Stop | None = None) -> None:
        with use_session(session := self.caller()):
            await self.sessions.free(session, session_id, stop)

    async def turns(self, stored: Stored, most: int) -> tuple[list[PastTurn], int]:
        with use_session(self.caller()):
            return await self.sessions.turns(stored, most)

    def model(self, stored: Stored) -> dict[str, Any]:
        return self.sessions.model(self.caller(), stored)

    async def effects(self, stored: Stored) -> tuple[list[dict[str, str]], bool]:
        with use_session(self.caller()):
            return await self.sessions.effects(stored)

    async def delete(self, session_id: str) -> None:
        with use_session(session := self.caller()):
            await self.sessions.delete(session, session_id)

    def turn(self, session_id: str) -> CarriedTurn | None:
        return self.sessions.turn(self.caller(), session_id)

    async def hold(self, session_id: str, holder: Holder, *, take: bool) -> None:
        await self.sessions.hold(self.caller(), session_id, holder, take=take)

    def let_go(self, session_id: str, holder: Holder) -> None:
        self.sessions.let_go(session_id, holder)
