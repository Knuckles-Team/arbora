"""The one HTTP client of all model requests of a host (ARBORA-HOST-R053.4).

A model is made for each run. A client of its own would read all trusted certificates
again, on the loop that serves everybody, and would open its connections anew.
"""

from __future__ import annotations

import asyncio
from typing import Any
from weakref import WeakKeyDictionary

from arbora.core.trust_store import trusted_certificates

__all__ = ["ModelClients"]

#: What the model library gives to a client that it makes itself.
_ANSWER_S, _CONNECT_S = 600.0, 5.0
_CONNECTIONS, _KEPT_OPEN = 1_000, 100


class ModelClients:
    """One client for each event loop, because its connections belong to that loop."""

    def __init__(self) -> None:
        self._kept: WeakKeyDictionary[Any, tuple[Any, Any]] = WeakKeyDictionary()

    def __call__(self) -> Any:
        """The client of the running loop; ``None`` outside of one."""
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return None
        trust = trusted_certificates()
        kept = self._kept.get(loop)
        if kept is None or kept[0] is not trust:
            kept = self._kept[loop] = (trust, _made(trust))
        return kept[1]


def _made(trust: Any) -> Any:
    import httpx2

    return httpx2.AsyncClient(
        verify=trust,
        timeout=httpx2.Timeout(_ANSWER_S, connect=_CONNECT_S),
        limits=httpx2.Limits(
            max_connections=_CONNECTIONS, max_keepalive_connections=_KEPT_OPEN
        ),
    )
