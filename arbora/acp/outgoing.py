"""A call of a run that would send something away, shown in the session (ARBORA-ACP-R001.11.12)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from functools import partial
from types import MappingProxyType
from typing import Any
from uuid import uuid4

import acp
from acp import schema

from arbora.agent_runs import require_run_effect
from arbora.core.answer_json import answer_default
from arbora.core.tool_work import only_waits

from .bypass_here import NO_BYPASS_HERE, FolderBypass
from .coding_session import EffectDecision
from .effect_book import EffectBook
from .effects import text_digest
from .run_question import ONCE_OR_NOT, PersonsAnswer, whole_call

__all__ = ["OutgoingCall", "Standing", "never_stands", "sending"]

#: The decision about something that a yes for the session can cover: by its name and the
#: answer of the person, or without an answer.
Standing = Callable[[str, str | None], EffectDecision]
_FOR_THIS_CALL = EffectDecision("permission_required")


def never_stands(_name: str, answer: str | None) -> EffectDecision:
    """Nothing is covered beyond the one call that the person read."""
    return EffectDecision("granted") if answer == "allow_once" else _FOR_THIS_CALL


@dataclass(frozen=True)
class OutgoingCall:
    """One call exactly as it would leave."""

    call: Mapping[str, Any]
    why: str
    #: The connector whose reads one yes can cover until the session ends.
    reads_at: str = ""
    #: The call stays with the person: it is about rights, pays, or runs anything.
    stays: bool = False
    #: It goes to the open web, to an outside system or to an address that was chosen.
    leaves: bool = False
    method: str = "arbora/call"

    @property
    def dangers(self) -> tuple[str, ...]:
        return (self.why,)

    @property
    def digest(self) -> str:
        return text_digest(
            json.dumps(self.call, sort_keys=True, default=answer_default)
        )

    @property
    def stands_as(self) -> str:
        """The name of the yes for the session; empty when only this call can have one."""
        return f"read at {self.reads_at}" if self.reads_at else ""

    @property
    def options(self) -> list[schema.PermissionOption]:
        """No is the first answer. A yes for the session names what it covers."""
        if not self.reads_at:
            return [*ONCE_OR_NOT]
        text = f"Yes, reads at {self.reads_at}, until this session ends"
        always = schema.PermissionOption(
            option_id="allow_always", name=text, kind="allow_always"
        )
        return [*ONCE_OR_NOT, always]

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
    session: str,
    person: PersonsAnswer,
    book: EffectBook,
    out: OutgoingCall,
    standing: Standing = never_stands,
    *,
    bypass: FolderBypass = NO_BYPASS_HERE,
) -> AsyncIterator[bool]:
    """Whether the person lets the call go; it is on record before and after.

    A call that breaks off keeps its open entry: nobody knows whether it arrived.
    """
    ask = partial(_asked, session, person, out)
    decision = await _decided(out, standing, bypass, ask=ask)
    # The run may have been stopped, or a right withdrawn, while the person read.
    await require_run_effect()
    if decision.outcome not in _GOES:
        await book.not_sent(out, "refused")
        yield False
        return
    entry = await book.begin(out, _GOES[decision.outcome])
    yield True
    await book.end(entry, "done")


#: The decisions that let a call leave, and how the record names the yes.
_GOES: Mapping[str, str] = MappingProxyType(
    {"granted": "once", "standing": "session", "bypass": "bypass"}
)


async def _decided(
    out: OutgoingCall,
    standing: Standing,
    bypass: FolderBypass,
    *,
    ask: Callable[[], Awaitable[str | None]],
) -> EffectDecision:
    decision = await _without_asking(out, standing, bypass)
    if decision.outcome == "permission_required":
        return _answered(out, standing, await ask())
    return decision


async def _without_asking(
    out: OutgoingCall, standing: Standing, bypass: FolderBypass
) -> EffectDecision:
    """What a yes for the session or the bypass of the person says already."""
    decision = _covered(out, standing)
    if decision.outcome != "permission_required":
        return decision
    lets = await bypass.lets_call(stays=out.stays, leaves=out.leaves)
    return EffectDecision("bypass") if lets else decision


def _covered(out: OutgoingCall, standing: Standing) -> EffectDecision:
    """What a yes for the session covers already."""
    return standing(out.stands_as, None) if out.stands_as else _FOR_THIS_CALL


def _answered(
    out: OutgoingCall, standing: Standing, answer: str | None
) -> EffectDecision:
    """What the answer of the person says about this call."""
    stands = standing if out.stands_as else never_stands
    return stands(out.stands_as, answer)


async def _asked(session: str, person: PersonsAnswer, out: OutgoingCall) -> str | None:
    """The answer of the person to exactly this call."""
    about = {"digest": out.digest, "kind": "outgoing", "dangers": list(out.dangers)}
    async with only_waits(for_a_person=True):
        return await person.ask_person(session, out.question(), out.options, about)
