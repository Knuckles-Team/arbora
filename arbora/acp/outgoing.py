"""A call of a run that would send something away, shown in the session (ARBORA-ACP-R001.11.12)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

import acp
from acp import schema

from arbora.agent_runs import require_run_effect
from arbora.core.tool_work import only_waits

from .effect_book import EffectBook
from .effects import text_digest
from .run_question import ONCE_OR_NOT, PersonsAnswer, whole_call

__all__ = ["OutgoingCall", "sending"]


@dataclass(frozen=True)
class OutgoingCall:
    """One call exactly as it would leave."""

    call: Mapping[str, Any]
    why: str
    method: str = "arbora/call"

    @property
    def dangers(self) -> tuple[str, ...]:
        return (self.why,)

    @property
    def digest(self) -> str:
        return text_digest(json.dumps(self.call, sort_keys=True, default=str))

    def question(self) -> Any:
        text = whole_call(self.call)
        return schema.ToolCallUpdate(
            tool_call_id=uuid4().hex,
            title=str(self.call.get("op") or self.call.get("intent") or "a call"),
            kind="other",
            status="pending",
            raw_input=dict(self.call),
            content=[acp.tool_content(acp.text_block(text))],
        )


@asynccontextmanager
async def sending(
    session: str, person: PersonsAnswer, book: EffectBook, out: OutgoingCall
) -> AsyncIterator[bool]:
    """Whether the person lets the call go; it is on record before and after.

    A call that breaks off keeps its open entry: nobody knows whether it arrived.
    """
    about = {"digest": out.digest, "kind": "outgoing", "dangers": list(out.dangers)}
    async with only_waits(for_a_person=True):
        chosen = await person.ask_person(session, out.question(), ONCE_OR_NOT, about)
    # The run may have been stopped, or a right withdrawn, while the person read.
    await require_run_effect()
    if chosen != "allow_once":
        await book.not_sent(out, "refused")
        yield False
        return
    entry = await book.begin(out, "once")
    yield True
    await book.end(entry, "done")
