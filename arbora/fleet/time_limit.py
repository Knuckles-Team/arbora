"""A limit for several requests to a provider together (ARBORA-IDENTITY-R059.7).

The time-out of a client holds for each step of a request, so a slow provider could keep
one renewal busy for longer than its claim. After the limit nobody waits for the work any
more, and it sends nothing more.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextvars import copy_context

from arbora.fleet.remote_oauth_tokens import ProviderUnanswered

__all__ = ["ProviderTooSlow", "within"]


_TOO_SLOW = "the provider took too long"


class ProviderTooSlow(ProviderUnanswered):
    """The time is over while a request can still be on its way."""


def within[T](
    seconds: float,
    work: Callable[[Callable[[], None]], T],
    late: Callable[[T], object],
) -> T:
    """The result of ``work``, which calls its argument before each request.

    A result that comes after the limit goes to ``late``, in the thread of the work: no
    answer of a provider is lost without a word.

    Raises:
        ProviderTooSlow: ``seconds`` are over.
    """
    over, turn = threading.Event(), threading.Lock()

    def still() -> None:
        if over.is_set():
            raise ProviderTooSlow(_TOO_SLOW)

    def done() -> list[T]:
        result = work(still)
        with turn:
            in_time = not over.is_set()
            answered.extend([result] * in_time)
        if not in_time:
            late(result)
        return answered

    answered: list[T] = []
    pool = ThreadPoolExecutor(max_workers=1)
    answer = pool.submit(copy_context().run, done)
    pool.shutdown(wait=False)
    try:
        return answer.result(timeout=seconds)[0]
    except TimeoutError:
        with turn:
            over.set()
        if answered:
            return answered[0]
        raise ProviderTooSlow(_TOO_SLOW) from None
