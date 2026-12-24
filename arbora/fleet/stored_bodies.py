"""The component bodies of the last catalog, kept as one engine record.

A restart lists the components and asks the engine for each body that this process does
not have. With this record it asks once (ARBORA-FLEET-R067.2). The record proves nothing:
a body is found only under the digest of its own bytes, and the engine's listing names
the digest that a component has now. A body that is damaged, old or foreign is never
found, and the reader asks the engine for it.
"""

from __future__ import annotations

import logging
import zlib
from collections.abc import Awaitable, Callable, Iterable
from typing import Final

from arbora.fleet.declarations import KnownBodies

logger = logging.getLogger(__name__)

BODIES_NAMESPACE: Final = "arbora.fleet-catalog"
BODIES_KEY: Final = "component-bodies"
_LENGTH: Final = 4
#: What one record may hold unpacked; a larger one is not read.
MAX_UNPACKED: Final = 256 * 1024 * 1024


def pack_bodies(bodies: Iterable[bytes]) -> bytes:
    return zlib.compress(
        b"".join(len(body).to_bytes(_LENGTH) + body for body in bodies), 6
    )


def unpack_bodies(record: bytes) -> list[bytes]:
    """The bodies of one record; ``ValueError`` when it is not whole."""
    unpacker = zlib.decompressobj()
    try:
        data = unpacker.decompress(record, MAX_UNPACKED)
    except zlib.error as damaged:
        raise ValueError("the record cannot be unpacked") from damaged
    if not unpacker.eof:
        raise ValueError("the record is cut off or too large")
    bodies, at = [], 0
    while at < len(data):
        start = at + _LENGTH
        end = start + int.from_bytes(data[at:start])
        if end > len(data):
            raise ValueError("the record is cut off")
        bodies.append(data[start:end])
        at = end
    return bodies


class StoredBodies:
    """The known bodies of this process, filled from the record and written back to it."""

    def __init__(
        self,
        known: KnownBodies,
        *,
        fetch: Callable[[], Awaitable[bytes | None]],
        store: Callable[[bytes], Awaitable[None]],
    ) -> None:
        self._known = known
        self._fetch = fetch
        self._store = store
        self._read = False
        self._stored: frozenset[str] = frozenset()
        self._served: dict[str, bytes] = {}

    def get(self, digest: str) -> bytes | None:
        return self._known.get(digest)

    async def load(self) -> None:
        """Read the record once per process; without it the bodies are read one by one."""
        if self._read:
            return
        self._read = True
        try:
            record = await self._fetch()
            bodies = unpack_bodies(record) if record else []
        except (RuntimeError, ValueError, OSError) as exc:
            logger.warning("the stored component bodies are not used: %s", exc)
            return
        self._stored = frozenset(self._known.put(body) for body in bodies)

    def served(self, bodies: dict[str, bytes]) -> None:
        """Note what the last whole catalog holds, by digest."""
        self._served = bodies

    @property
    def waiting(self) -> bool:
        """Whether the record differs from what the catalog holds."""
        return bool(self._served) and self._stored != self._served.keys()

    async def save(self) -> None:
        """Write the record when the catalog holds other bodies than it does."""
        if not self.waiting:
            return
        served = self._served
        await self._store(pack_bodies(served[key] for key in sorted(served)))
        self._stored = frozenset(served)
