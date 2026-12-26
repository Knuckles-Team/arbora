"""What a person sees of a run while it works (ARBORA-ACP-R001.10.3).

Each tool call of the model is one card with one id, from its start to its end. A
question about the call names the same id. Tool output is content for display only.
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

from .effects import Effect

__all__ = ["RunUpdates"]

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


class RunUpdates:
    """The updates of one turn, in the order of the run."""

    def __init__(self, send: Send, *, thinking: bool) -> None:
        self._send = send
        self._thinking = thinking
        self._open: dict[str, tuple[str, dict[str, Any]]] = {}

    async def observe(self, event: Any) -> None:
        """Show one event of the run; an event that nobody needs shows nothing."""
        if isinstance(event, FunctionToolCallEvent):
            await self._started(event.part)
        elif isinstance(event, FunctionToolResultEvent):
            await self._ended(event)
        elif isinstance(event, PartStartEvent):
            await self._said(event.part, getattr(event.part, "content", None))
        elif isinstance(event, PartDeltaEvent):
            await self._said(event.delta, getattr(event.delta, "content_delta", None))

    async def _said(self, part: Any, text: str | None) -> None:
        if isinstance(part, TextPart | TextPartDelta):
            update: Callable[[str], Any] = acp.update_agent_message_text
        elif self._thinking and isinstance(part, ThinkingPart | ThinkingPartDelta):
            update = acp.update_agent_thought_text
        else:
            return
        for offset in range(0, len(text or ""), CHUNK):
            await self._send(update((text or "")[offset : offset + CHUNK]))

    async def _started(self, part: ToolCallPart) -> None:
        try:
            args = part.args_as_dict()
        except ValueError:  # The model wrote no valid arguments; the run tells it so.
            args = {}
        self._open[part.tool_call_id] = (part.tool_name, args)
        path = args.get("path")
        await self._send(
            acp.start_tool_call(
                part.tool_call_id,
                _shown(_title(part.tool_name, args)),
                kind=_KINDS.get(part.tool_name, "other"),
                status="in_progress",
                locations=[schema.ToolCallLocation(path=path)]
                if isinstance(path, str)
                else None,
            )
        )

    async def _ended(self, event: FunctionToolResultEvent) -> None:
        part = event.part
        name, _args = self._open.pop(part.tool_call_id, ("", {}))
        content = (
            part.model_response_str() if hasattr(part, "model_response_str") else ""
        )
        failed = isinstance(part, RetryPromptPart) or _failed(content)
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
