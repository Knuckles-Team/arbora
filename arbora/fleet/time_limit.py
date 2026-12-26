"""One deadline for several requests to a provider together (ARBORA-IDENTITY-R059.7).

The time-out of a client holds for each step of a request, so a provider that sends one byte
now and then could keep one renewal busy for longer than its claim. At the deadline the
connections are closed, also in the middle of an answer, and nothing more is sent.
"""

from __future__ import annotations

import contextlib
import socket
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import httpx

from arbora.fleet.remote_oauth_tokens import OAuthDiscoveryError, ProviderUnanswered

__all__ = ["Exchange", "ProviderTooSlow", "one_exchange"]

_CONNECTED = "connection.connect_tcp.complete"


class ProviderTooSlow(ProviderUnanswered):
    """The time is over; the provider may have acted on a request that it got."""

    def __init__(self) -> None:
        super().__init__("the provider took too long")


class Exchange:
    """The requests of one exchange with a provider, which all end at one moment."""

    def __init__(self) -> None:
        self._turn = threading.Lock()
        self._over = False
        self._lines: list[socket.socket] = []

    @property
    def over(self) -> bool:
        return self._over

    def before(self, request: httpx.Request) -> None:
        """Called before each request; it raises when it is too late for one."""
        if self._over:
            raise ProviderTooSlow
        request.extensions = {**request.extensions, "trace": self._trace}

    def _trace(self, event: str, info: Mapping[str, Any]) -> None:
        """Keep a second handle of each new connection, which TLS does not replace."""
        if event != _CONNECTED:
            return
        line = info["return_value"].get_extra_info("socket").dup()
        with self._turn:
            self._lines.append(line)
            if self._over:
                _cut(line)

    def end(self) -> None:
        """The time is over: whoever reads or writes one of the connections stops now."""
        with self._turn:
            self._over = True
            for line in self._lines:
                _cut(line)

    def close(self) -> None:
        for line in self._lines:
            line.close()


def _cut(line: socket.socket) -> None:
    with contextlib.suppress(OSError):
        line.shutdown(socket.SHUT_RDWR)


@contextmanager
def one_exchange(seconds: float) -> Iterator[Exchange]:
    """An exchange that ends after ``seconds``, whatever the provider does.

    Raises:
        ProviderTooSlow: the time ended it.
    """
    exchange = Exchange()
    clock = threading.Timer(seconds, exchange.end)
    clock.daemon = True
    clock.start()
    try:
        yield exchange
    except (OAuthDiscoveryError, ProviderUnanswered, httpx.HTTPError):
        if exchange.over:
            raise ProviderTooSlow from None
        raise
    finally:
        clock.cancel()
        exchange.close()
