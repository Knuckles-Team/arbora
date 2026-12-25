"""The runs of the use cases leave room for the other clients of a real model.

Arbora keeps its own requests at the places of the model. It cannot see the requests of
another client, so the suite reads the counters of the model server while it runs. Beside
another client it leaves one place free. When a request waits at the server although
arbora keeps to its places, another client is held up, and the suite ends its runs.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager

__all__ = ["Courtesy", "OthersWait", "counters"]


class OthersWait(Exception):
    """Another client of the model waits, so no run of the suite goes on."""


def counters(text: str) -> tuple[int, int]:
    """The requests that the server works on, and those that wait there."""

    def total(name: str) -> int:
        rows = re.findall(rf"^vllm:{name}(?:{{[^}}]*}})?\s+(\S+)$", text, re.MULTILINE)
        return int(sum(float(row) for row in rows))

    return total("num_requests_running"), total("num_requests_waiting")


class Courtesy:
    """How many turns of the suite may be under way now; ``read`` gives the counters."""

    def __init__(self, places: int, read: Callable[[], tuple[int, int]] | None) -> None:
        self._places, self._read = places, read
        self._changed = threading.Condition()
        self._limit: int | None = None
        self.under_way = 0
        self.stopped = False
        self.most_others = 0

    def look(self) -> None:
        """Read the counters once and move the limit."""
        if self._read is None:
            return
        running, waiting = self._read()
        with self._changed:
            others = max(0, running - min(self.under_way, self._places))
            self.most_others = max(self.most_others, others)
            self._limit = max(0, self._places - others - 1) if others else None
            self.stopped = self.stopped or waiting > 0
            self._changed.notify_all()

    def _may_start(self) -> bool:
        return self.stopped or self._limit is None or self.under_way < self._limit

    @contextmanager
    def turn(self) -> Iterator[None]:
        with self._changed:
            self._changed.wait_for(self._may_start)
            self.require()
            self.under_way += 1
        try:
            yield
        finally:
            with self._changed:
                self.under_way -= 1
                self._changed.notify_all()

    def require(self) -> None:
        if self.stopped:
            raise OthersWait("another client of the model waits")

    @contextmanager
    def watching(self, seconds: float = 5.0) -> Iterator[None]:
        """Read the counters again and again while the block runs."""
        ended = threading.Event()

        def watch() -> None:
            while not ended.wait(seconds):
                self.look()

        self.look()
        watcher = threading.Thread(target=watch, daemon=True)
        watcher.start()
        try:
            yield
        finally:
            ended.set()
            watcher.join()
