"""A run waits for the word of its person, in its place or put aside (ARBORA-PTE-R005).

The record of the run names each question that a call of it waits for. The note is written
when the wait begins, and it is gone before the approved call is sent. So a run whose
arbora stopped in the wait goes on after the decision, and no call is sent twice.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
from collections.abc import (
    AsyncIterator,
    Awaitable,
    Callable,
    Iterable,
    Iterator,
    Mapping,
)
from contextlib import asynccontextmanager, contextmanager
from functools import partial
from types import MappingProxyType
from typing import Any

from arbora.api.invoke.asked_questions import QuestionState
from arbora.core.run_bounds import ProgramLimits, configured
from arbora.work_items import REFUSED_KEY, WAITS_KEY, refused_of, renewal, waits_of

__all__ = [
    "RunPutAside",
    "RunWaits",
    "WaitingPlaces",
    "all_decided",
    "call_digest",
    "let_go",
    "let_go_when_cut",
    "pages_of",
    "waits_of_run",
]

logger = logging.getLogger(__name__)

#: ``publish(draft, metadata)``: one event and the notes of the record, in one write.
Publish = Callable[[dict[str, Any], Mapping[str, Any]], Awaitable[Any]]


class RunPutAside(RuntimeError):
    """The run ended its work, not itself: it goes on once its question is decided."""

    def __init__(self, approval_id: str) -> None:
        super().__init__(f"the run waits for the question {approval_id}")
        self.approval_id = approval_id
        self.usage: Any = None


def _to_read(approvals: Iterable[Mapping[str, str]]) -> str:
    """The same for a client that shows only text."""
    pages = " ".join(one["page"] for one in approvals)
    return f"Waits for your decision. Decide here, and the work goes on: {pages}"


def pages_of(approval_ids: Iterable[str]) -> list[dict[str, str]]:
    """Each question with the page of arbora where its person decides."""
    return [
        {"approvalId": one, "page": f"/console/approve/{one}"}
        for one in sorted(approval_ids)
    ]


def waiting_message(
    approval_ids: Iterable[str], task_id: str, context_id: str
) -> dict[str, Any]:
    """What a client shows; only the person decides, on the page of arbora."""
    pages = pages_of(approval_ids)
    waits = {"type": "waits-for-person", "approvals": pages}
    return {
        "kind": "message",
        "role": "agent",
        "messageId": f"{task_id}:waits:{call_digest('', waits)[:16]}",
        "taskId": task_id,
        "contextId": context_id,
        "parts": [
            {"kind": "text", "text": _to_read(pages)},
            {"kind": "data", "data": waits},
        ],
    }


def _said(arguments: Mapping[str, Any]) -> dict[str, Any]:
    """The arguments that say something; a default that was filled in says nothing."""
    return {key: value for key, value in arguments.items() if value}


def call_digest(tool: str, arguments: Mapping[str, Any]) -> str:
    """Which call it is, without its content."""
    text = json.dumps([tool, _said(arguments)], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def _what_it_does(tool: str, arguments: Mapping[str, Any]) -> str:
    """Which act it is: another key or another word for the same act is the same act."""
    does = {key: arguments.get(key) for key in ("op", "params", "intent")}
    return call_digest(tool, does)


class WaitingPlaces:
    """How many runs of this process may wait in their place."""

    def __init__(self) -> None:
        self._taken = 0

    @contextmanager
    def one_of(self, most: int) -> Iterator[bool]:
        """Whether one of ``most`` places was free; it is held for the block."""
        free = self._taken < most
        self._taken += free
        try:
            yield free
        finally:
            self._taken -= free


class RunWaits:
    """The questions that the calls of one run wait for."""

    def __init__(
        self,
        publish: Publish | None,
        *,
        task_id: str,
        context_id: str,
        limits: ProgramLimits,
        places: WaitingPlaces,
        kept: Mapping[str, str] = MappingProxyType({}),
        refused: Mapping[str, str] = MappingProxyType({}),
        parks: bool = False,
    ) -> None:
        self._publish = publish
        self._names = {"task_id": task_id, "context_id": context_id}
        self.limits, self._places = limits, places
        self._waits, self._refused = dict(kept), dict(refused)
        #: Those that a call of this process waits for, or that were there before it.
        self._live = set(kept)
        self._turn = asyncio.Lock()
        #: Whether the run can be put aside: it is a first run, and its work is kept.
        self.parks = parks and publish is not None

    @contextmanager
    def place(self) -> Iterator[float]:
        """A place to wait in; yields the seconds that the wait may last there."""
        if not self.parks:
            yield math.inf
            return
        with self._places.one_of(self.limits.waiting) as free:
            yield self.limits.wait_seconds if free else 0.0

    def question_of(self, tool: str, arguments: Mapping[str, Any]) -> str | None:
        """The question that this call waited for before arbora took up the run."""
        digest = call_digest(tool, arguments)
        return next((one for one, call in self._waits.items() if call == digest), None)

    def refused_question(self, tool: str, arguments: Mapping[str, Any]) -> str | None:
        """The question that the person answered with a no for the same act."""
        return self._refused.get(_what_it_does(tool, arguments))

    def refuse(self, approval_id: str, tool: str, args: Mapping[str, Any]) -> None:
        """Keep the no of the person; :meth:`over` writes it."""
        self._refused[_what_it_does(tool, args)] = approval_id

    def may_ask(self) -> bool:
        """Whether the run may put one more question to its person."""
        return len(self._waits) + len(self._refused) < self.limits.questions

    async def begun(self, approval_id: str, tool: str, args: Mapping[str, Any]) -> None:
        """Note and show that a call waits for ``approval_id``."""
        async with self._turn:
            self._live.add(approval_id)
            waits = {**self._waits, approval_id: call_digest(tool, args)}
            await self._write(waits)

    def left(self, approval_id: str) -> None:
        """The wait was cut off. The note stays, as the run may be put aside with it."""
        self._live.discard(approval_id)

    async def over(self, approval_id: str) -> None:
        """Forget a question that is decided, before anything is sent for it."""
        async with self._turn:
            if approval_id in self._waits:
                await self._write(
                    {k: v for k, v in self._waits.items() if k != approval_id}
                )
            self._live.discard(approval_id)

    async def forget_left(self) -> None:
        """Forget the waits that were cut off in a run that went on without them."""
        async with self._turn:
            waits = {k: v for k, v in self._waits.items() if k in self._live}
            if waits != self._waits:
                await self._write(waits)

    async def _write(self, waits: dict[str, str]) -> None:
        if self._publish is not None:
            notes = {WAITS_KEY: waits, REFUSED_KEY: self._refused}
            await self._publish(self._event(waits), notes if self.parks else {})
        self._waits = waits

    def _event(self, waits: Mapping[str, str]) -> dict[str, Any]:
        draft: dict[str, Any] = {
            **self._names,
            "kind": "status-update",
            "state": "input-required" if waits else "working",
            "final": False,
        }
        if waits:
            draft["message"] = waiting_message(
                waits, self._names["task_id"], self._names["context_id"]
            )
        return draft


async def waits_of_run(
    events: Any,
    read: Callable[[], Any],
    claim: Mapping[str, Any],
    places: WaitingPlaces,
    *,
    task_id: str,
    context_id: str,
    parks: bool,
) -> RunWaits | None:
    """The questions of a run, with those of its record when it goes on.

    ``read`` gives the record. ``None`` without the event log. In a coding session the
    client asks the person and the call waits there, so nothing of it stands in the record.
    """
    from arbora.agent_runs import native_stream_protocol

    if events is None:
        return None
    waits = partial(
        RunWaits,
        task_id=task_id,
        context_id=context_id,
        limits=configured(events.config).program,
        places=places,
    )
    if native_stream_protocol() == "acp":
        return waits(None)
    item = await asyncio.to_thread(read) or {}
    item_id = str(item.get("work_item_id") or "")

    async def publish(draft: dict[str, Any], notes: Mapping[str, Any]) -> None:
        await events.publish(item_id, draft, claim=claim, metadata=notes)

    kept, refused = waits_of(item), refused_of(item)
    return waits(publish, kept=kept, refused=refused, parks=parks)


def let_go(work_engine: Any, item_id: str, claim: Any) -> None:
    """Give up the hold of a run that was put aside, so that it can go on soon."""
    from .run_worker import worker_of

    renewal(worker_of(claim) or work_engine, item_id, claim, lease_ttl_s=0.0)


@asynccontextmanager
async def let_go_when_cut(
    work_engine: Any, item_id: str, claim: Any
) -> AsyncIterator[None]:
    """Give up the hold of a run whose arbora ends, so that nobody waits for it."""
    try:
        yield
    except asyncio.CancelledError:
        try:
            await asyncio.to_thread(let_go, work_engine, item_id, claim)
        except Exception:
            logger.warning(
                "the hold of run %s was not given up", item_id, exc_info=True
            )
        raise


async def all_decided(
    questions: Any, tenant: str, person: str, item: Mapping[str, Any]
) -> bool:
    """Whether no question that the run waits for is open any more.

    One that is gone counts as decided: the run then hears that nobody approved it. One
    that can not be read just now is looked at again later.
    """
    run_item = str(item.get("work_item_id") or "")
    for approval_id in waits_of(item):
        try:
            state = await questions.state(tenant, person, run_item, approval_id)
        except Exception:
            logger.warning("question %s was not read", approval_id, exc_info=True)
            return False
        if state is QuestionState.OPEN:
            return False
    return True
