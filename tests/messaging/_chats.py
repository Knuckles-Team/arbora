"""The chats of a host without the host: its records in memory and a door that answers."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

from arbora.messaging.chat_links import ChatLink, ChatLinks
from arbora.messaging.chat_runs import ChatRefused, ChatRuns, PersonGone
from arbora.messaging.chat_turns import ChatTurn, ChatTurns, Origin, key_of
from arbora.messaging.models import SendOutcome

from ..a2a._kept_records import KeptRecords

TENANT, ANN, BEN = "tenant:one", "usr:ann", "usr:ben"
PAGE = "https://arbora.example.test"


class Rows:
    """One store for each namespace, as the engine keeps them; ``down`` answers nothing."""

    def __init__(self) -> None:
        self.held: dict[str, KeptRecords] = {}
        self.down = False

    async def _send(
        self, method: str, params: dict[str, Any], graph: Any, *, idempotency_key: Any
    ) -> Any:
        await asyncio.sleep(0)
        if self.down:
            raise ConnectionError("the engine does not answer")
        store = self.held.setdefault(params["namespace"], KeptRecords())
        return await store._send(method, params, graph, idempotency_key=idempotency_key)

    def text(self) -> str:
        """Everything that is stored, keys and values."""
        return "".join(
            key + value.decode()
            for store in self.held.values()
            for key, (value, _version) in store.rows.items()
        )


def message(text: str, number: str = "1", *, user: str = "7", **more: Any) -> ChatTurn:
    origin = Origin("telegram", user, user)
    return ChatTurn(
        key=key_of(origin, number),
        chat=origin.chat(),
        at_ms=int(number),
        origin=origin,
        message_id=number,
        text=text,
        **more,
    )


class Door:
    """The operations of arbora: runs that end when a test says so."""

    def __init__(self, *, signed_in: bool = True) -> None:
        self.signed_in, self.page_origin = signed_in, PAGE
        self.calls: list[tuple[str, str, dict[str, Any], str]] = []
        self.gone: set[str] = set()
        self.audited: list[ChatLink] = []
        self.refuse: dict[str, ChatRefused] = {}
        self.starts: dict[str, str] = {}
        self.ends: dict[str, str] = {}
        self.questions: list[dict[str, Any]] = []
        self.answer: Callable[[str], str | None] = lambda text: f"done: {text}"

    async def person(self, link: ChatLink | None) -> Any:
        if link is not None and link.principal in self.gone:
            raise PersonGone("PERSON_DISABLED")
        return SimpleNamespace(who="" if link is None else link.principal)

    async def call(
        self, session: Any, op: str, params: Mapping[str, Any], key: str = ""
    ) -> Mapping[str, Any]:
        await asyncio.sleep(0)
        self.calls.append((session.who, op, dict(params), key))
        if op in self.refuse:
            raise self.refuse[op]
        return getattr(self, "_" + op.replace(".", "_"))(params, key)

    def _agents_run(self, params: Any, key: str) -> Any:
        if key not in self.starts:
            self.starts[key] = f"task-{len(self.starts) + 1}"
            said = self.answer(params["message"]["parts"][0]["text"])
            if said is not None:
                self.ends[self.starts[key]] = said
        return {"id": self.starts[key]}

    def _agents_tasks_get(self, params: Any, _key: str) -> Any:
        task = params["task_id"]
        said = self.ends.get(task)
        state = "working" if said is None else "completed"
        return {
            "id": task,
            "status": {
                "state": state,
                "message": {"parts": [{"kind": "text", "text": said or ""}]},
            },
            "metadata": {"arbora": {"openQuestions": self.questions}},
        }

    def _approvals_list(self, _params: Any, _key: str) -> Any:
        return {"items": self.questions}

    def _agents_tasks_cancel(self, params: Any, _key: str) -> Any:
        self.ends[params["task_id"]] = "stopped"
        return {}

    async def read_files(self, session: Any, turn: ChatTurn, text: str) -> str:
        return text + "".join(f"[file {one['handle']}]" for one in turn.files)

    @asynccontextmanager
    async def linked(self, link: ChatLink) -> AsyncIterator[None]:
        self.audited.append(link)
        yield

    async def bypass(self, session: Any, text: str) -> str | None:
        return None

    async def status(self) -> str:
        return "Connected: telegram"

    def ops(self, name: str) -> list[tuple[str, str, dict[str, Any], str]]:
        return [call for call in self.calls if call[1] == name]


class Chats:
    """One process that works on the chats, over rows that outlive it."""

    def __init__(
        self,
        rows: Rows,
        door: Door,
        outcomes: list[SendOutcome] | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        more = {} if clock is None else {"clock": clock}
        self.links = ChatLinks(lambda: rows, **more)
        self.sent: list[tuple[str, str]] = []
        self.outcomes = outcomes if outcomes is not None else []
        self.signed_in = door.signed_in
        self.turns = ChatTurns(lambda: rows)
        self.runs = ChatRuns(
            self.turns, self.links, door, self._send, burst_s=0.01, sleep=self._sleep
        )

    async def _sleep(self, _seconds: float) -> None:
        await asyncio.sleep(0.004)

    async def _send(self, origin: Origin, text: str) -> SendOutcome:
        became = self.outcomes.pop(0) if self.outcomes else SendOutcome.ARRIVED
        if became in (SendOutcome.ARRIVED, SendOutcome.UNKNOWN):
            self.sent.append((origin.channel_id, text))
        return became

    async def take(self, turn: ChatTurn, name: str = "") -> bool:
        return await self.runs.take(turn, name)

    async def idle(self) -> None:
        """Until every message is done."""
        async with asyncio.timeout(10):
            while self.runs._lanes or await self.turns.open():
                await asyncio.sleep(0.002)

    async def until(self, true: Callable[[], Any]) -> None:
        async with asyncio.timeout(10):
            while not true():
                await asyncio.sleep(0.002)

    async def link(self, principal: str = ANN, user: str = "7") -> str:
        code, _ends = await self.links.new_code(TENANT, principal)
        turn = message(f"/link {code}", f"9{user}", user=user)
        assert await self.take(turn, "Ada")
        await self.idle()
        [found] = [
            one for one in await self.links.held_by(TENANT) if one.user_id == user
        ]
        self.sent.clear()
        return found.link_id


async def serving(rows: Rows, door: Door, **more: Any) -> Chats:
    chats = Chats(rows, door, **more)
    await chats.runs.serve("telegram")
    return chats
