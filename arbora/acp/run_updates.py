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

from .effects import Effect

__all__ = ["RunUpdates", "kept_card", "missing_card", "nothing_said"]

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
#: The answer of these is the content of the client's own file; a card names the file.
_UNSHOWN = frozenset({"read_file"})

Send = Callable[[Any], Awaitable[None]]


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


def _title(name: str, args: Mapping[str, Any]) -> str:
    said = args.get("path") or args.get("pattern")
    if name == "run_command":
        said = " ".join([str(args.get("command", "")), *(args.get("args") or ())])
    return f"{name} {said}" if said else name


def _failed(content: Any) -> bool:
    """Whether the tool told the model that it did not do its work."""
    if not (isinstance(content, str) and content.startswith('{"error"')):
        return False
    try:
        return "reason" in json.loads(content)
    except ValueError:
        return False


def _answer_of(part: Any) -> str:
    said = getattr(part, "model_response_str", None)
    return said() if said else ""


def _args_of(step: KeptStep) -> dict[str, Any]:
    try:
        args = json.loads(step.args)
    except ValueError:  # It was cut, so only the name of the tool is shown.
        return {}
    return args if isinstance(args, dict) else {}


def kept_card(step: KeptStep, turn: int) -> Any:
    """One step of an earlier turn as one card that has ended."""
    about = {"history": True, "state": step.state}
    if step.parent:
        about |= {"parent": f"{turn}:{step.parent}", "seq": step.seq}
    text = [acp.tool_content(acp.text_block(step.result))] if step.result else None
    card = acp.start_tool_call(
        f"{turn}:{step.id}",
        _title(step.tool, _args_of(step)),
        kind=_KINDS.get(step.tool, "other"),
        status="completed" if step.state == "done" else "failed",
        content=text,
    )
    card.field_meta = {"arbora": about}
    return card


def missing_card(turn: int) -> Any:
    """Says that steps of an earlier turn are not shown."""
    title = "Some steps of this turn are not shown"
    card = acp.start_tool_call(f"{turn}:missing", title, status="completed")
    card.field_meta = {"arbora": {"history": True, "state": "left out"}}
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

    async def observe(self, event: Any) -> None:
        """Show one event of the run; an event that nobody needs shows nothing."""
        if isinstance(event, PartDeltaEvent):
            await self._said(event.delta, getattr(event.delta, "content_delta", None))
            return
        await self.let_out()
        if isinstance(event, FunctionToolCallEvent):
            await self._started(event.part)
        elif isinstance(event, FunctionToolResultEvent):
            await self._ended(event)
        elif isinstance(event, PartStartEvent):
            await self._said(event.part, getattr(event.part, "content", None))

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

    async def _started(self, part: ToolCallPart) -> None:
        try:
            args = part.args_as_dict()
        except ValueError:  # The model wrote no valid arguments; the run tells it so.
            args = {}
        self._open[part.tool_call_id] = (part.tool_name, args)
        await self._learn(part, args)
        path = args.get("path")
        await self._send(
            acp.start_tool_call(
                part.tool_call_id,
                _shown(hidden(_title(part.tool_name, args))),
                kind=_KINDS.get(part.tool_name, "other"),
                status="in_progress",
                locations=[schema.ToolCallLocation(path=path)]
                if isinstance(path, str)
                else None,
            )
        )

    async def _learn(self, part: ToolCallPart, args: Mapping[str, Any]) -> None:
        """What a call outside of the folder says about its secrets."""
        if part.tool_name not in _KINDS:
            shown = await shown_call(part.tool_name, args, self._declared)
            self._instead[part.tool_call_id] = shown.instead

    async def _ended(self, event: FunctionToolResultEvent) -> None:
        part = event.part
        name, _args = self._open.pop(part.tool_call_id, ("", {}))
        answer = _answer_of(part)
        failed = isinstance(part, RetryPromptPart) or _failed(answer)
        content = self._instead.pop(part.tool_call_id, "") or hidden(answer)
        shown = failed or name not in _UNSHOWN
        await self._send(
            acp.update_tool_call(
                part.tool_call_id,
                status="failed" if failed else "completed",
                content=[acp.tool_content(acp.text_block(_shown(content)))]
                if shown and content
                else None,
            )
        )

    def call_of(self, effect: Effect, asked: Mapping[str, Any]) -> str | None:
        """The id of the open tool call that ``effect`` belongs to."""
        names = _EFFECT_TOOLS.get(effect.method, ())
        key = "command" if effect.method == "terminal/create" else "path"
        for call_id, (name, args) in self._open.items():
            if name in names and args.get(key) == asked.get(key):
                return call_id
        return None
