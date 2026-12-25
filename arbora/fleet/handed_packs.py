"""Packs that the first handshake of a start hands on to the onboarding (ARBORA-FLEET-R041.30).

The handshake has a session to every connector anyway. It asks for the finished pack over
it, together with the tools and the release evidence. The onboarding would need a session
of its own for the same bytes. They count for nothing until the release is proven and names
their digest, as if the onboarding had read them.
"""

from __future__ import annotations

import base64
import logging
import threading
from collections import OrderedDict
from collections.abc import Sequence
from typing import Any

from scion_sdk.artifacts.delivered_pack import MAX_FILE_BYTES, PACK_URI

__all__ = ["HandedPacks", "HandedSession"]

logger = logging.getLogger(__name__)

#: What all kept files together may take; the packs of 110 connectors take 3 MB.
MAX_KEPT_BYTES = 64 << 20


async def _file(session: Any) -> bytes | None:
    """The served file; ``None`` for a server that gives no binary content there."""
    answer = await session.read_resource(PACK_URI)
    contents: Sequence[Any] = getattr(answer, "contents", ())
    blob = getattr(contents[0], "blob", None) if len(contents) == 1 else None
    if not isinstance(blob, str) or len(blob) > (MAX_FILE_BYTES + 2) // 3 * 4:
        return None
    return base64.b64decode(blob, validate=True)


class HandedPacks:
    """The files of one start by server, each with the evidence of the same session."""

    def __init__(self, max_bytes: int = MAX_KEPT_BYTES) -> None:
        self._max_bytes = max_bytes
        self._lock = threading.Lock()
        self._kept: OrderedDict[str, tuple[str, bytes]] = OrderedDict()
        #: The first handshakes ask; a later probe of a server needs no pack.
        self.wanted = False
        #: The servers whose lists are compared later, each asked once more for its pack.
        self._later: set[str] = set()

    def want_of(self, server: str) -> None:
        """The next question to this server also asks for its pack."""
        self._later.add(server)

    def _wants(self, server: str) -> bool:
        asked = self.wanted or server in self._later
        self._later.discard(server)
        return asked

    async def ask(self, server: str, session: Any) -> bytes | None:
        """The file, when this start wants it; a server without one is no fault."""
        if not self._wants(server):
            return None
        try:
            return await _file(session)
        except Exception:  # the onboarding asks itself, and names the fault
            logger.debug("%s hands no pack on", server, exc_info=True)
            return None

    def keep(self, server: str, evidence: str, packed: bytes | None) -> None:
        """Keep one file until it is taken; the oldest go when they are too large."""
        if not packed or not evidence:
            return
        with self._lock:
            self._kept[server] = (evidence, packed)
            self._kept.move_to_end(server)
            while sum(len(kept[1]) for kept in self._kept.values()) > self._max_bytes:
                self._kept.popitem(last=False)

    def take(self, server: str, evidence: str) -> bytes | None:
        """The file that came with exactly this evidence; it is given once."""
        with self._lock:
            kept = self._kept.pop(server, None)
        return kept[1] if kept and kept[0] == evidence else None


class HandedSession:
    """Answers the one read of a delivered pack with the file at hand."""

    def __init__(self, packed: bytes) -> None:
        self._packed = packed

    async def read_resource_bytes(self, _uri: str, _max_bytes: int) -> bytes:
        return self._packed
