"""A held call of a run, shown to the person who works with it (ARBORA-ACP-R001.11.11).

The engine holds the call and the question, and `approvals.decide` alone answers it, with
every rule that it has. This only shows the question where the person is. A person who can
not answer here, such as one without sign-in, reads where the answer is given instead.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
from collections.abc import Callable, Coroutine, Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import uuid4

import acp
from acp import schema

from arbora.core.answer_json import answer_default

__all__ = ["ONCE_OR_NOT", "PersonsAnswer", "RunQuestions", "text_parts", "whole_call"]

logger = logging.getLogger(__name__)

#: Calls one operation of arbora as the person of the connection.
Ask = Callable[[str, dict[str, Any]], Coroutine[Any, Any, Mapping[str, Any]]]
_ELSEWHERE = "This waits for your decision on the approvals page of arbora."
ONCE_OR_NOT = (
    schema.PermissionOption(option_id="reject", name="No", kind="reject_once"),
    schema.PermissionOption(
        option_id="allow_once", name="Yes, once", kind="allow_once"
    ),
)


class PersonsAnswer(Protocol):
    """What a connection offers to show a question and to take its answer."""

    async def ask_person(
        self, session_id: str, call: Any, options: Any, about: Mapping[str, Any]
    ) -> str | None:
        """The option that the person chose; nothing when they chose none."""

    async def tell_person(self, session_id: str, update: Any) -> None:
        """Show something that needs no answer."""


def whole_call(call: Mapping[str, Any]) -> str:
    """The whole call as it would leave; nothing of it is left out."""
    return json.dumps(call, indent=2, ensure_ascii=False, default=answer_default)


def text_parts(*texts: str) -> list[Any]:
    """The texts of a question, in the order in which the person reads them."""
    return [acp.tool_content(acp.text_block(text)) for text in texts]


def _question(
    item: Mapping[str, Any], sent: Mapping[str, Any]
) -> tuple[Any, dict[str, Any]]:
    """The question with the call as the run sent it.

    The page of arbora hides an argument that a tool calls a secret. The run is the work of
    this person, and what is hidden could be exactly what must not leave.
    """
    about = {
        "digest": item["plan_digest"],
        "kind": "connector",
        "money": item["money"],
        "why": item["why_asked"],
    }
    call = schema.ToolCallUpdate(
        tool_call_id=uuid4().hex,
        title=str(item["op"]),
        kind="other",
        status="pending",
        raw_input=dict(sent),
        content=text_parts(str(item["why_asked"]), whole_call(sent)),
    )
    return call, about


def _told(item: Mapping[str, Any]) -> dict[str, Any]:
    """Why the person can not decide here, and where they can."""
    why = item["decide"]["approve"]
    told = {name: why[name] for name in ("reason", "next_step") if why.get(name)}
    return {"arbora": {"approval": item["approval_id"], "page": True, **told}}


async def _to_its_end(deciding: asyncio.Task[Any]) -> None:
    """The decision; one that has begun is not cut off when nobody waits any more."""
    try:
        await asyncio.shield(deciding)
    except asyncio.CancelledError:
        await _finished(deciding)
        raise


async def _finished(deciding: asyncio.Task[Any]) -> None:
    """Wait for a decision that has begun, also when a stop comes more than once.

    The decision has the time limit of every call of arbora, so this wait ends.
    """
    while not deciding.done():
        try:
            await asyncio.wait({deciding})
        except asyncio.CancelledError:
            logger.info("a stop waits for a decision that has begun")
    if not deciding.cancelled() and (failed := deciding.exception()) is not None:
        logger.warning("a decision that had begun failed", exc_info=failed)


@dataclass(frozen=True, repr=False)
class RunQuestions:
    """Shows the held calls of one session, outside of the rights of the run."""

    session: str
    person: PersonsAnswer
    ask: Ask
    #: Where the person themselves acts: the run and its scopes are not in it.
    outside: contextvars.Context

    async def show(self, approval_id: str, call: Mapping[str, Any]) -> None:
        """Show the question and give the answer to arbora, which judges it.

        The question can be closed at any moment: it was decided elsewhere, or the run was
        stopped. An answer that is on its way to arbora is not cut off by that. It runs to
        its end, so that its entry in the audit is closed too.
        """
        await self._decide(await self._outside(self._answered(approval_id, call)))

    async def _decide(self, said: dict[str, Any] | None) -> None:
        if said is not None:
            await _to_its_end(self._outside(self.ask("approvals.decide", said)))

    def _outside[T](self, work: Coroutine[Any, Any, T]) -> asyncio.Task[T]:
        return asyncio.create_task(work, context=self.outside.copy())

    async def _answered(
        self, approval_id: str, call: Mapping[str, Any]
    ) -> dict[str, Any] | None:
        """The decision of the person; nothing when they gave none here."""
        answer = await self.ask("approvals.get", {"approval_id": approval_id})
        item = answer["item"]
        if not item["decide"]["approve"]["allowed"] or item["state"] != "pending":
            await self._elsewhere(item)
            return None
        question, about = _question(item, call)
        chosen = await self.person.ask_person(
            self.session, question, [*ONCE_OR_NOT], about
        )
        if chosen is None:
            return None
        return {
            "approval_id": approval_id,
            "plan_digest": item["plan_digest"],
            "decision": "approved" if chosen == "allow_once" else "denied",
            "reason": "answered in the coding session",
        }

    async def _elsewhere(self, item: Mapping[str, Any]) -> None:
        card = schema.ToolCallStart(
            session_update="tool_call",
            tool_call_id=uuid4().hex,
            title=f"Waits for you: {item['op']}",
            kind="other",
            status="pending",
            content=[acp.tool_content(acp.text_block(_ELSEWHERE))],
            field_meta=_told(item),
        )
        await self.person.tell_person(self.session, card)
