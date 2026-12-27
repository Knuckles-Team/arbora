"""What a person sees of a run while it works (ARBORA-ACP-R001.10.3).

Each tool call of the model is one card with one id, from its start to its end. A
question about the call names the same id. Tool output is content for display only. The
secrets of the calls of a run are masked in every update, as in its records.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Mapping
from types import MappingProxyType
from typing import Any

import acp
from acp import schema
from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    PartDeltaEvent,
    PartStartEvent,
    RetryPromptPart,
    TextPart,
    TextPartDelta,
    ThinkingPart,
    ThinkingPartDelta,
    ToolCallPart,
)

from arbora.a2a.kept_steps import KeptStep
from arbora.access.call_words import NOTHING_SAID, Declared, DeclaredOf, shown_call
from arbora.core.call_secrets import CallSecrets, current_secrets, hidden
from arbora.core.inside_calls import InsideCall

from .effects import Effect
from .kept_steps import FILE_TOOLS
from .refusal_words import PROGRAM, own_refusal, said_of_kept, said_to_person, state_of
from .shown_calls import came_of, title_of

__all__ = ["RunUpdates", "ending_card", "kept_card", "missing_card", "nothing_said"]

#: The longest piece of text in one update, and the longest shown tool answer.
CHUNK = 4096
SHOWN_BYTES = 16384

_KINDS: Mapping[str, schema.ToolKind] = MappingProxyType(
    {
        "read_file": "read",
        "list_files": "search",
        "search_files": "search",
        "edit_file": "edit",
        "write_file": "edit",
        "apply_patch": "edit",
        "run_command": "execute",
    }
)
_EFFECT_TOOLS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "fs/write_text_file": ("edit_file", "write_file"),
        "terminal/create": ("run_command",),
        "fs/apply_patch": ("apply_patch",),
    }
)
#: The answer of these is the content of the client's own file; a card names the file. A
#: program can hand on the same content, and each of its calls has a card of its own.
_UNSHOWN = frozenset({"read_file", PROGRAM})

Send = Callable[[Any], Awaitable[None]]
#: The program around a call and the number of the call there; empty without one.
Place = Mapping[str, Any]
_TOP: Place = MappingProxyType({})


#: Shows one piece of the text or of the thinking of the model.
Said = Callable[[str], Any]


async def nothing_said(_server: str, _tool: str) -> Declared:
    """Without a fleet nobody knows what a tool declares."""
    return NOTHING_SAID


def _shown(text: str) -> str:
    raw = text.encode()
    if len(raw) <= SHOWN_BYTES:
        return text
    head = raw[:SHOWN_BYTES].decode("utf-8", "ignore")
    return f"{head}\n[cut: {len(head.encode())} of {len(raw)} bytes shown here]"


def _answer_of(part: Any) -> str:
    said = getattr(part, "model_response_str", None)
    return said() if said else ""


def _args_of(step: KeptStep) -> dict[str, Any]:
    try:
        args = json.loads(step.args)
    except ValueError:  # It was cut, so only the name of the tool is shown.
        return {}
    return args if isinstance(args, dict) else {}


def _came(tool: str, state: str, rows: int | None) -> dict[str, str]:
    """How much a call brought that did its work."""
    return came_of(tool, rows) if state == "done" else {}


def _kept_words(step: KeptStep) -> str:
    """What a person reads of a kept step; the size of a file is only for the model."""
    if step.state != "done":
        return said_of_kept(step.result)
    return "" if step.tool in FILE_TOOLS else step.result


def kept_card(step: KeptStep, turn: int) -> Any:
    """One step of an earlier turn as one card that has ended."""
    about = {"history": True, "state": step.state}
    if step.parent:
        about |= {"parent": f"{turn}:{step.parent}", "seq": step.seq}
    came, said = _came(step.tool, step.state, step.rows), _kept_words(step)
    about |= came
    text = [acp.tool_content(acp.text_block(said))] if said else None
    card = acp.start_tool_call(
        f"{turn}:{step.id}",
        title_of(step.tool, _args_of(step)),
        kind=_KINDS.get(step.tool, "other"),
        status="completed" if step.state == "done" else "failed",
        content=text,
    )
    card.field_meta = {"arbora": about}
    return card


def missing_card(turn: int) -> Any:
    """Says that steps of an earlier turn are not shown."""
    title = "Some steps of this turn are not shown"
    return _word_of(turn, "missing", title, "left out")


def ending_card(turn: int, *, stopped: bool) -> Any:
    """Says that an earlier turn has no answer because it was stopped, or it failed."""
    if stopped:
        return _word_of(turn, "end", "Stopped", "stopped")
    return _word_of(turn, "end", "This turn failed", "turn failed")


def _word_of(turn: int, name: str, title: str, state: str) -> Any:
    card = acp.start_tool_call(f"{turn}:{name}", title, status="completed")
    card.field_meta = {"arbora": {"history": True, "state": state}}
    return card


def _with_end(place: Place, refusal: str) -> Place:
    """How a call inside of a program ended; a refusal of the person says it itself."""
    return {**place, "state": state_of(refusal)} if place and refusal else place


def _failed(refusal: str, place: Place) -> bool:
    return bool(refusal) or place.get("state", "done") != "done"


def _is_about(args: Mapping[str, Any], key: str, asked: Any) -> bool:
    """Of a call with very long arguments only the start is known here."""
    return args.get("whole") is False or args.get(key) == asked


def _placed(card: Any, place: Place) -> Any:
    """``card`` with its place below the card of a program, and how the call ended."""
    if place:
        card.field_meta = {"arbora": dict(place)}
    return card


class RunUpdates:
    """The updates of one turn, in the order of the run."""

    def __init__(
        self, send: Send, *, thinking: bool, declared: DeclaredOf = nothing_said
    ) -> None:
        self._send = send
        self._thinking = thinking
        self._declared = declared
        #: The calls whose answer no card shows, and what stands there instead.
        self._instead: dict[str, str] = {}
        #: Text that could end inside of a secret, with the way to show it.
        self._held: tuple[Said, str, CallSecrets] | None = None
        self._open: dict[str, tuple[str, dict[str, Any]]] = {}
        self._handlers: Mapping[type[Any], Send] = {
            PartStartEvent: self._part,
            FunctionToolCallEvent: self._call,
            FunctionToolResultEvent: self._ended,
            InsideCall: self._inside,
        }

    async def observe(self, event: Any) -> None:
        """Show one event of the run; an event that nobody needs shows nothing."""
        if isinstance(event, PartDeltaEvent):
            await self._said(event.delta, getattr(event.delta, "content_delta", None))
            return
        await self.let_out()
        handler = self._handlers.get(type(event))
        if handler is not None:
            await handler(event)

    async def _part(self, event: PartStartEvent) -> None:
        await self._said(event.part, getattr(event.part, "content", None))

    async def _call(self, event: FunctionToolCallEvent) -> None:
        await self._started(event.part)

    async def _said(self, part: Any, text: str | None) -> None:
        if isinstance(part, TextPart | TextPartDelta):
            update: Said = acp.update_agent_message_text
        elif self._thinking and isinstance(part, ThinkingPart | ThinkingPartDelta):
            update = acp.update_agent_thought_text
        else:
            return
        await self._written(update, text or "")

    async def _written(self, update: Said, text: str) -> None:
        """Show ``text`` up to where a secret could go on in the next piece."""
        whole, secrets = (self._held[1] if self._held else "") + text, current_secrets()
        # Without a secret in this run every piece goes out as it comes.
        cut = len(whole) if secrets.empty else secrets.ready(whole)
        self._held = (update, whole[cut:], secrets) if whole[cut:] else None
        await self._show(update, whole[:cut], secrets)

    async def let_out(self) -> None:
        """Show what was held back: the text has ended, so no secret goes on in it."""
        held, self._held = self._held, None
        if held is not None:
            await self._show(*held)

    async def _show(self, update: Said, text: str, secrets: CallSecrets) -> None:
        text = secrets.hidden(text)
        for offset in range(0, len(text), CHUNK):
            await self._send(update(text[offset : offset + CHUNK]))

    async def _inside(self, call: InsideCall) -> None:
        """A call inside of a program is a card of its own below that of the program."""
        event = call.event
        place: dict[str, Any] = {"parent": call.parent, "seq": call.seq}
        if isinstance(event, FunctionToolCallEvent):
            await self._started(event.part, place)
        else:
            came = _came(str(event.part.tool_name), call.state, call.rows)
            place |= {"state": call.state, **came}
            await self._ended(event, place)

    async def _started(self, part: ToolCallPart, place: Place = _TOP) -> None:
        try:
            args = part.args_as_dict()
        except ValueError:  # The model wrote no valid arguments; the run tells it so.
            args = {}
        self._open[part.tool_call_id] = (part.tool_name, args)
        await self._learn(part, args)
        path = args.get("path")
        card = acp.start_tool_call(
            part.tool_call_id,
            _shown(hidden(title_of(part.tool_name, args))),
            kind=_KINDS.get(part.tool_name, "other"),
            status="in_progress",
            locations=[schema.ToolCallLocation(path=path)]
            if isinstance(path, str)
            else None,
        )
        await self._send(_placed(card, place))

    async def _learn(self, part: ToolCallPart, args: Mapping[str, Any]) -> None:
        """What a call outside of the folder says about its secrets."""
        if part.tool_name not in _KINDS:
            shown = await shown_call(part.tool_name, args, self._declared)
            self._instead[part.tool_call_id] = shown.instead

    async def _ended(self, event: FunctionToolResultEvent, place: Place = _TOP) -> None:
        part = event.part
        name, _args = self._open.pop(part.tool_call_id, ("", {}))
        answer = _answer_of(part)
        refusal = own_refusal(name, answer)
        place = _with_end(place, refusal)
        failed = isinstance(part, RetryPromptPart) or _failed(refusal, place)
        content = self._instead.pop(part.tool_call_id, "") or hidden(answer)
        shown = failed or name not in _UNSHOWN
        card = acp.update_tool_call(
            part.tool_call_id,
            status="failed" if failed else "completed",
            content=[acp.tool_content(acp.text_block(_shown(said_to_person(content))))]
            if shown and content
            else None,
        )
        await self._send(_placed(card, place))

    def call_of(self, effect: Effect, asked: Mapping[str, Any]) -> str | None:
        """The id of the open tool call that ``effect`` belongs to."""
        names = _EFFECT_TOOLS.get(effect.method, ())
        key = "command" if effect.method == "terminal/create" else "path"
        for call_id, (name, args) in self._open.items():
            if name in names and _is_about(args, key, asked.get(key)):
                return call_id
        return None
