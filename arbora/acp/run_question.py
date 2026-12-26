"""A held call of a run, shown to the person who works with it (ARBORA-ACP-R001.11.11).

The engine holds the call and the question, and `approvals.decide` alone answers it, with
every rule that it has. This only shows the question where the person is. A person who can
not answer here, such as one without sign-in, reads where the answer is given instead.
"""

from __future__ import annotations

import asyncio
import contextvars
import json
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import uuid4

import acp
from acp import schema

__all__ = ["PersonsAnswer", "RunQuestions"]

#: Calls one operation of arbora as the person of the connection.
Ask = Callable[[str, dict[str, Any]], Awaitable[Mapping[str, Any]]]
_ELSEWHERE = "This waits for your decision on the approvals page of arbora."
_OPTIONS = [
    schema.PermissionOption(option_id="reject", name="No", kind="reject_once"),
    schema.PermissionOption(
        option_id="allow_once", name="Yes, once", kind="allow_once"
    ),
]


class PersonsAnswer(Protocol):
    """What a connection offers to show a question and to take its answer."""

    async def ask_person(
        self, session_id: str, call: Any, options: Any, about: Mapping[str, Any]
    ) -> str | None:
        """The option that the person chose; nothing when they chose none."""

    async def tell_person(self, session_id: str, update: Any) -> None:
        """Show something that needs no answer."""


def _words(call: Mapping[str, Any]) -> str:
    """The whole call as it would leave; nothing of it is left out."""
    return json.dumps(call, indent=2, ensure_ascii=False, default=str)


def _question(item: Mapping[str, Any]) -> tuple[Any, dict[str, Any]]:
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
        raw_input=dict(item["call"]),
        content=[acp.tool_content(acp.text_block(_words(item["call"])))],
    )
    return call, about


@dataclass(frozen=True, repr=False)
class RunQuestions:
    """Shows the held calls of one session, outside of the rights of the run."""

    session: str
    person: PersonsAnswer
    ask: Ask
    #: Where the person themselves acts: the run and its scopes are not in it.
    outside: contextvars.Context

    async def show(self, approval_id: str) -> None:
        """Show the question and give the answer to arbora, which judges it."""
        asked = self._show(approval_id)
        await asyncio.create_task(asked, context=self.outside.copy())

    async def _show(self, approval_id: str) -> None:
        answer = await self.ask("approvals.get", {"approval_id": approval_id})
        item = answer["item"]
        if not item["decide"]["approve"]["allowed"] or "call" not in item:
            await self._elsewhere(item)
            return
        call, about = _question(item)
        chosen = await self.person.ask_person(self.session, call, _OPTIONS, about)
        if chosen is None:
            return
        decision = "approved" if chosen == "allow_once" else "denied"
        said = {"approval_id": approval_id, "plan_digest": item["plan_digest"]}
        reason = "answered in the coding session"
        await self.ask(
            "approvals.decide", {**said, "decision": decision, "reason": reason}
        )

    async def _elsewhere(self, item: Mapping[str, Any]) -> None:
        about = {"arbora": {"approval": item["approval_id"], "page": True}}
        card = schema.ToolCallStart(
            session_update="tool_call",
            tool_call_id=uuid4().hex,
            title=f"Waits for you: {item['op']}",
            kind="other",
            status="pending",
            content=[acp.tool_content(acp.text_block(_ELSEWHERE))],
            field_meta=about,
        )
        await self.person.tell_person(self.session, card)
