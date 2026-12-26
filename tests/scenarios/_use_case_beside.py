"""What a small request meets while the agents work (ARBORA-HOST-R053).

Arbora answers all its callers on one loop. A piece of work that holds this loop shows as
a small request that waits, so the suite sends one all the time and keeps every answer.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx

__all__ = ["Beside", "small_request"]

#: How long a small request may take while the agents work, in milliseconds.
BOUND_MS = 250.0
_PAUSE_S = 0.05


def small_request(base_url: str) -> Callable[[], None]:
    """The smallest answer of arbora, over one connection that stays open."""
    client = httpx.Client(base_url=base_url, timeout=60)

    def ask() -> None:
        client.get("/health").raise_for_status()

    return ask


@dataclass(slots=True)
class Beside:
    """The time of each small request: when it was sent, and its milliseconds."""

    ask: Callable[[], None]
    bound_ms: float = BOUND_MS
    took: list[tuple[float, float]] = field(default_factory=list)

    def once(self) -> None:
        at, began = time.time(), time.perf_counter()
        self.ask()
        self.took.append((at, round((time.perf_counter() - began) * 1000, 1)))

    @contextmanager
    def asking(self) -> Iterator[None]:
        """Send one small request after the other while the block runs."""
        ended = threading.Event()

        def go_on() -> None:
            while not ended.wait(_PAUSE_S):
                self.once()

        asker = threading.Thread(target=go_on, daemon=True)
        asker.start()
        try:
            yield
        finally:
            ended.set()
            asker.join()

    @property
    def late(self) -> list[tuple[float, float]]:
        """The requests that took longer than the bound."""
        return [each for each in self.took if each[1] > self.bound_ms]

    @property
    def told(self) -> dict[str, Any]:
        """For the report: how many, the middle one, the slowest, and each late one."""
        times = sorted(ms for _, ms in self.took)
        return {
            "requests": len(times),
            "middle_ms": times[len(times) // 2] if times else None,
            "slowest_ms": times[-1] if times else None,
            "bound_ms": self.bound_ms,
            "late": self.late,
        }
