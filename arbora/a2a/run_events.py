"""A run's live events as A2A stream events (ARBORA-A2A-R001.4.1).

``RunEventObserver`` is the run's stream observer. It turns the model's text
deltas and the run's tool calls and tool results into drafts and hands each one
to the one event publisher (``A2AEventLog.publish``), which redacts it and
writes it durably before it can be delivered. Nothing here keeps an event: the
only state is the not yet flushed tail of the answer text.

Answer text is flushed up to its last whitespace, so a secret that a model
streams across two deltas is never split over two events the redactor sees
apart. A tool call shows what its approver would read, and a secret argument of it stays
hidden in every later event (ARBORA-A2A-R022.5). Then tool arguments and results are
redacted and cut to a fixed size. The answer of a tool that makes a new secret is not
shown: it is for the run alone.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, Any

from arbora.access.call_words import (
    NOTHING_SAID,
    Declared,
    DeclaredOf,
    ShownCall,
    shown_call,
)
from arbora.api.invoke.screening import ScreenSettings, redact_result
from arbora.core.answer_json import written
from arbora.core.call_secrets import current_secrets, hidden

from .live_text import LiveText

if TYPE_CHECKING:
    # It loads the agent library, which the start of the server does without.
    from arbora.core.inside_calls import InsideCall

__all__ = ["RunEventObserver", "declared_by"]

#: Text is flushed as one event once this many characters are ready.
FLUSH_CHARS = 512
#: Tool arguments and results are cut to this many characters.
MAX_TOOL_CHARS = 4_000

#: What stands in the place of a part of an answer.
_INCOMPLETE = "This answer is incomplete: the run ended before it had a result."

_NO_END: Mapping[str, Any] = MappingProxyType({})
#: The place of a call that the model made itself.
_TOP: Mapping[str, Any] = MappingProxyType({})

Publish = Callable[[dict[str, Any]], Awaitable[Any]]


def declared_by(runtime: Any) -> DeclaredOf:
    """What the tools of the host's fleet say, read at each call."""

    async def ask(server: str, tool: str) -> Declared:
        gateway = getattr(runtime, "bindings", {}).get("fleet_gateway")
        if gateway is None:
            return NOTHING_SAID
        found: Declared = await gateway.said_by(server, tool)
        return found

    return ask


async def nothing_said(_server: str, _tool: str) -> Declared:
    """A host without a fleet knows no declaration, so an event shows names only."""
    return NOTHING_SAID


def _went_well(part: Any) -> bool:
    returned = getattr(part, "part_kind", "") == "tool-return"
    return returned and getattr(part, "outcome", None) in (None, "success")


def _said(part: Any) -> str:
    """The answer of a tool as the model reads it."""
    said = getattr(part, "model_response_str", None)
    return said() if said else str(getattr(part, "content", ""))


def _step_begun(steps: Any, part: Any) -> dict[str, Any] | None:
    """What is kept of a call when it is a step in the folder of a person."""
    if steps is None:
        return None
    try:
        args = part.args_as_dict()
    except ValueError:  # The model wrote no valid arguments; the run tells it so.
        args = {}
    begun: dict[str, Any] | None = steps.begun(part.tool_call_id, part.tool_name, args)
    return begun


class RunEventObserver:
    """Publish one run's text deltas, tool calls and tool results."""

    def __init__(
        self,
        publish: Publish,
        *,
        task_id: str,
        context_id: str,
        screen: ScreenSettings,
        declared: DeclaredOf = nothing_said,
        steps: Any = None,
        show: Callable[[dict[str, Any]], None] | None = None,
        flush_chars: int = FLUSH_CHARS,
    ) -> None:
        self._screen = screen
        self._declared = declared
        #: What stays of a step in the folder of a person; ``None`` for every other run.
        self._steps = steps
        #: The calls whose answer no event shows, and what stands there instead.
        self._unshown: dict[str, str] = {}
        self._publish = publish
        self._task_id = task_id
        self._context_id = context_id
        self._flush_chars = flush_chars
        self._pending = ""
        self._live = LiveText(show, task_id, context_id)
        self._handlers: Mapping[Any, Callable[[Any], Awaitable[None]]] = {
            "part_start": self._part,
            "part_delta": self._delta,
            "function_tool_call": self._call,
            "function_tool_result": self._result,
            "inside_call": self._inside,
        }
        #: Every character already published as an answer chunk.
        self.streamed = ""
        #: Whether an event of the run could not be stored.
        self.lost = False

    async def _send(self, draft: dict[str, Any]) -> None:
        """Publish ``draft``; a run whose event is not stored ends, and its end says so."""
        try:
            await self._publish(draft)
        except Exception:
            self.lost = True
            raise

    @property
    def artifact_id(self) -> str:
        return f"{self._task_id}:reply"

    async def __call__(self, event: Any) -> None:
        handler = self._handlers.get(getattr(event, "event_kind", None))
        if handler is not None:
            await handler(event)

    async def _part(self, event: Any) -> None:
        text = getattr(event.part, "content", None)
        if getattr(event.part, "part_kind", None) == "text" and text:
            await self._text(text)

    async def _delta(self, event: Any) -> None:
        delta = getattr(event.delta, "content_delta", None)
        if getattr(event.delta, "part_delta_kind", None) == "text" and delta:
            await self._text(delta)

    async def _call(self, event: Any) -> None:
        await self.flush()
        await self._called(event.part)

    async def _result(self, event: Any) -> None:
        await self.flush()
        await self._answered(event.part)

    async def _inside(self, call: InsideCall) -> None:
        """A call inside of a program stands below the call of its program."""
        await self.flush()
        place = {"parentToolCallId": call.parent, "seq": call.seq, **call.brought}
        if call.state:
            await self._answered(call.event.part, state=call.state, place=place)
        else:
            await self._called(call.event.part, place)

    async def _called(self, part: Any, place: Mapping[str, Any] = _TOP) -> None:
        shown = await self._shown(part)
        if shown.instead:
            self._unshown[part.tool_call_id] = shown.instead
        detail = {"args": self._bounded(shown.arguments), **place}
        await self._tool("tool-call", part.tool_call_id, part.tool_name, detail)

    async def _shown(self, part: Any) -> ShownCall:
        step = _step_begun(self._steps, part)
        if step is not None:
            return ShownCall(step)
        return await shown_call(part.tool_name, part.args, self._declared)

    async def _answered(
        self, part: Any, *, state: str = "", place: Mapping[str, Any] = _TOP
    ) -> None:
        call_id = getattr(part, "tool_call_id", "")
        step = None if self._steps is None else self._steps.ended(call_id, _said(part))
        detail = self._other(part, state) if step is None else self._step(step, state)
        name = getattr(part, "tool_name", None) or ""
        await self._tool("tool-result", call_id, name, {**detail, **place})

    def _step(self, step: tuple[str, str], state: str) -> dict[str, Any]:
        """The end of a step in the folder of a person."""
        text, end = step
        # A step that raised said nothing itself, and then the harness knows its end.
        state = end if state in ("", "done") else state
        return {"result": self._bounded(text), "ok": state == "done", "state": state}

    def _other(self, part: Any, state: str) -> dict[str, Any]:
        """The end of any other call; ``state`` is empty for a call of the model."""
        said = {"state": state} if state else {}
        went_well = _went_well(part) and state in ("", "done")
        return {"result": self._answer(part), "ok": went_well, **said}

    def _answer(self, part: Any) -> str:
        """The answer of a tool, or its size when it holds secrets."""
        instead = self._unshown.get(getattr(part, "tool_call_id", ""))
        content = getattr(part, "content", "")
        if instead:
            return f"{instead} {len(str(content))} characters."
        return self._bounded(content)

    def _bounded(self, value: Any) -> str:
        value = hidden(value)
        text = value if isinstance(value, str) else written(value)
        text = hidden(text)  # what only the dump turned into text
        return str(redact_result(text, self._screen)[0])[:MAX_TOOL_CHARS]

    async def _text(self, text: str) -> None:
        self._pending += text
        if len(self._pending) >= self._flush_chars:
            await self.flush()
        self._live.offer(len(self.streamed), self._ready)

    def _ready(self) -> str:
        """The text that waits for its event, as far as no secret can go on in it."""
        ready = self._pending[: current_secrets().ready(self._pending)]
        return str(redact_result(hidden(ready), self._screen)[0])

    async def flush(self, *, last: bool = False) -> None:
        """Publish the ready text; keep a trailing partial word unless ``last``."""
        if last:
            ready, self._pending = self._pending, ""
        else:
            cut = current_secrets().ready(self._pending)
            ready, self._pending = self._pending[:cut], self._pending[cut:]
        if not ready:
            return
        await self._chunk(ready, last=False)

    async def _chunk(
        self, text: str, *, last: bool, end: Mapping[str, Any] = _NO_END
    ) -> None:
        text = hidden(text)
        await self._send(
            {
                "task_id": self._task_id,
                "context_id": self._context_id,
                "kind": "artifact-update",
                "state": None,
                "final": False,
                "artifact": {
                    "artifactId": self.artifact_id,
                    "name": "reply",
                    "parts": [{"kind": "text", "text": text}],
                    **end,
                },
                "append": bool(self.streamed),
                "last_chunk": last,
            }
        )
        self.streamed += text

    async def finish(self, reply: str | None) -> bool:
        """Close the answer artifact; ``True`` once an answer event is published.

        Streamed text that equals the reply closes with an empty last chunk; a
        reply that differs replaces the artifact whole. Without streamed text
        the whole reply is one event, as before.
        """
        await self.flush(last=True)
        if not self.streamed:
            return False
        reply = hidden(reply)
        if reply is not None and reply != self.streamed:
            self.streamed = ""
            await self._chunk(reply, last=True)
        else:
            await self._chunk("", last=True)
        return True

    async def give_up(self, reason: str) -> None:
        """Replace what was streamed: the run ended without a result.

        Nothing closes the artifact, so no reader takes the part of an answer for a whole
        one. ``reason`` is the closed end of the run (ARBORA-A2A-R038).
        """
        self._pending = ""
        if not self.streamed:
            return
        self.streamed = ""
        end = {"metadata": {"incomplete": True, "endReason": str(reason)}}
        await self._chunk(_INCOMPLETE, last=False, end=end)

    async def _tool(
        self, kind: str, call_id: str, name: str, detail: dict[str, Any]
    ) -> None:
        await self._send(
            {
                "task_id": self._task_id,
                "context_id": self._context_id,
                "kind": "status-update",
                "state": "working",
                "final": False,
                "message": {
                    "kind": "message",
                    "role": "agent",
                    "messageId": f"{self._task_id}:{kind}:{call_id}",
                    "taskId": self._task_id,
                    "contextId": self._context_id,
                    "parts": [
                        {
                            "kind": "data",
                            "data": {
                                "type": kind,
                                "toolCallId": call_id,
                                "toolName": name,
                                **detail,
                            },
                        }
                    ],
                },
            }
        )
