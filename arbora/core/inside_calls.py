"""The calls inside of a program, for whoever watches the run (ARBORA-ACP-R001.10.5).

The model writes a program, and the program calls the tools. The stream of the model has
only the program. The harness tells each call inside to the port of a run for its durable
events, and this port hands it to the one watcher of the run beside the events of the model.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

from pydantic_ai.messages import (
    FunctionToolCallEvent,
    FunctionToolResultEvent,
    ToolCallPart,
    ToolReturnPart,
)

__all__ = ["InsideCall", "inside_calls_port"]

Watcher = Callable[[Any], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class InsideCall:
    """The start or the end of one call inside of a program."""

    event: FunctionToolCallEvent | FunctionToolResultEvent
    #: The call of the program, and the place of this one in it.
    parent: str
    seq: int
    #: How it ended, as the harness knows it; empty at the start.
    state: str = ""
    #: How many rows its whole result has; ``None`` when it is no list.
    rows: int | None = None
    event_kind: str = "inside_call"

    @property
    def brought(self) -> dict[str, int]:
        """The number of rows for a record; empty when nobody knows one."""
        return {} if self.rows is None else {"rows": self.rows}


def _text_of(result: Any) -> Any:
    """The answer; the harness shows only the start of a long one."""
    if not (isinstance(result, Mapping) and result.get("whole") is False):
        return result
    begins = str(result.get("begins") or "")
    left = int(result.get("characters") or 0) - len(begins)
    return f"{begins}\n[cut: {left} characters left out here]"


def _inside(kind: str, content: Mapping[str, Any]) -> InsideCall | None:
    """The call that ``content`` tells of; nothing for any other event of a run."""
    parent, state = content.get("parent_tool_call_id"), str(content.get("state") or "")
    if not parent or state == "waits":  # The question itself is shown to the person.
        return None
    name, call_id = str(content["name"]), str(content["tool_call_id"])
    seq = int(content["seq"])
    if kind == "tool_call":
        args = content.get("arguments")
        part = ToolCallPart(name, args if isinstance(args, dict) else {}, call_id)
        return InsideCall(FunctionToolCallEvent(part), str(parent), seq)
    answer = ToolReturnPart(name, _text_of(content.get("result")), call_id)
    # The end that the harness could not learn has one word in every record of arbora.
    state = "unknown" if state == "unclear" else state
    return InsideCall(
        FunctionToolResultEvent(answer), str(parent), seq, state, content.get("rows")
    )


class _Told:
    """The port of one watched run; it stores nothing itself."""

    def __init__(self, watcher: Watcher) -> None:
        self._watcher = watcher

    async def publish(self, kind: str, content: Mapping[str, Any]) -> None:
        call = _inside(kind, content)
        if call is not None:
            await self._watcher(call)


def inside_calls_port(watcher_of: Callable[[str], Watcher | None]) -> Any:
    """The port ``durable_run_events`` of the harness; ``watcher_of`` knows a run by its id."""

    @asynccontextmanager
    async def port(request: Any) -> AsyncIterator[_Told | None]:
        watcher = watcher_of(str(request.run_id))
        yield None if watcher is None else _Told(watcher)

    return port
