"""A turn as the next connection reads it (ARBORA-ACP-R001.11.18)."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable, Iterator
from typing import Any

import acp
from acp import schema

__all__ = ["end_of", "joined"]

logger = logging.getLogger(__name__)

#: How much text one update has when a turn is shown again.
_SHOWN_AGAIN = 65_536
_TEXTS = ("agent_message_chunk", "agent_thought_chunk")


def joined(updates: Iterable[Any]) -> Iterator[Any]:
    """The updates with the pieces of one text put together."""
    held: Any = None
    parts: list[str] = []
    for update in updates:
        text = _text_of(update)
        same = held is not None and update.session_update == held.session_update
        if text is not None and same and sum(map(len, parts)) < _SHOWN_AGAIN:
            parts.append(text)
            continue
        if held is not None:
            yield _with_text(held, parts)
        held, parts = (None, []) if text is None else (update, [text])
        if held is None:
            yield update
    if held is not None:
        yield _with_text(held, parts)


def _text_of(update: Any) -> str | None:
    if update.session_update not in _TEXTS:
        return None
    text = getattr(update.content, "text", None)
    return text if isinstance(text, str) else None


def _with_text(update: Any, parts: list[str]) -> Any:
    return update.model_copy(update={"content": acp.text_block("".join(parts))})


def end_of(task: asyncio.Task[schema.PromptResponse]) -> dict[str, Any]:
    """How a turn ended, in the words of the answer that it would have had."""
    if task.cancelled():
        return {"stopReason": "cancelled"}
    error = task.exception()
    if error is None:
        return {"stopReason": task.result().stop_reason}
    if isinstance(error, acp.RequestError):
        return {"error": error.to_error_obj()}
    logger.warning("a turn failed", exc_info=error)
    return {"error": {"code": -32001, "message": "Run failed"}}
