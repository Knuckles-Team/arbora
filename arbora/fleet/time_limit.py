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


class ProviderTooSlow(ProviderUnanswered):
    """The time is over while a request can still be on its way."""


def within[T](seconds: float, work: Callable[[Callable[[], None]], T]) -> T:
    """The result of ``work``, which calls its argument before each request.

    Raises:
        ProviderTooSlow: ``seconds`` are over.
    """
    over = threading.Event()

    def still() -> None:
        if over.is_set():
            raise ProviderTooSlow("the provider took too long")

    pool = ThreadPoolExecutor(max_workers=1)
    answer = pool.submit(copy_context().run, work, still)
    pool.shutdown(wait=False)
    try:
        return answer.result(timeout=seconds)
    except TimeoutError:
        over.set()
        raise ProviderTooSlow("the provider took too long") from None
