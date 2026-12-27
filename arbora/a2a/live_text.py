"""The newest text of a run on its way, beside its stored events (ARBORA-A2A-R001.4.2).

A stored event holds a block of text. Until a block is full, a watcher in this process sees
the newest text as a live frame. The frame has no number, is stored nowhere and replaces
the one before it, so a lost one costs nothing: the next stored event has the whole text.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable, Mapping
from typing import Any

__all__ = ["LiveText", "Waiter", "wire_live"]

#: At most one frame in this time; what came in between is in the next one.
_EVERY_S = 0.08


class Waiter(asyncio.Event):
    """Wakes one stream, and holds the one live frame that it has not sent yet."""

    def __init__(self) -> None:
        super().__init__()
        #: Whether an event was stored since the stream last read the log.
        self.stored = True
        self._live: Mapping[str, Any] | None = None

    def note_stored(self) -> None:
        # The stored event has the text of the frame, so the frame is over.
        self.stored, self._live = True, None
        self.set()

    def show(self, frame: Mapping[str, Any]) -> None:
        self._live = frame
        self.set()

    def reading(self) -> None:
        """The stream reads the log now."""
        self.stored = False
        if self._live is None:  # Else the frame that came before still has to be sent.
            self.clear()

    def take_live(self) -> Mapping[str, Any] | None:
        """The waiting frame, unless the log has to be read first."""
        if self.stored:
            return None
        frame, self._live = self._live, None
        self.clear()
        return frame


class LiveText:
    """Makes the live frames of one run."""

    def __init__(
        self,
        show: Callable[[dict[str, Any]], None] | None,
        task_id: str,
        context_id: str,
    ) -> None:
        self._show = show
        self._names = {"task_id": task_id, "context_id": context_id}
        self._last = 0.0

    def offer(self, offset: int, ready: Callable[[], str]) -> None:
        """Show what is ``ready`` after ``offset`` characters of the answer, if it is time."""
        now = time.monotonic()
        if self._show is None or now - self._last < _EVERY_S:
            return
        self._last = now
        if text := ready():
            self._show({**self._names, "offset": offset, "text": text})


def wire_live(frame: Mapping[str, Any]) -> dict[str, Any]:
    """A frame as an event of the protocol; a client that does not know it loses nothing."""
    live = {"offset": frame["offset"], "text": frame["text"]}
    return {
        "taskId": frame["task_id"],
        "contextId": frame["context_id"],
        "kind": "status-update",
        "status": {"state": "working"},
        "final": False,
        "metadata": {"arbora": {"live": live}},
    }
