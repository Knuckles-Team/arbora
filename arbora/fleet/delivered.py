"""Take the finished pack that a released connector brings along (ARBORA-FLEET-R041.27).

The release built the pack, and the release record names the digest of its bytes. Arbora
asks the running connector for them with one request. When it can not give them, they come
out of the wheel of the same release. Bytes with another digest are refused by name; a
live read never takes their place. Only a release without a pack is read piece by piece.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Collection
from typing import Any

from scion_sdk.artifacts.delivered_pack import (
    MAX_FILE_BYTES,
    PACK_PIN,
    PACK_URI,
    DeliveredPackError,
    document_pin,
    read_pack_document,
    read_pack_file,
)
from scion_sdk.artifacts.served_pack import pack_named
from scion_sdk.ports.errors import McpTransportError

__all__ = ["WheelDocument", "delivered_pack"]

logger = logging.getLogger(__name__)

#: Gets the document out of the wheel of the release; ``None`` when it holds none.
WheelDocument = Callable[[], Awaitable[bytes | None]]


async def delivered_pack(
    connector: str, session: Any, pins: Collection[str], wheel: WheelDocument
) -> Any | None:
    """The finished pack of this release; ``None`` when the release has none.

    Raises:
        DeliveredPackError: ``PACK_DIGEST_MISMATCH``, ``PACK_NOT_DELIVERED``,
            ``PACK_NOT_RECORDED`` for a pack that the proven release does not name, or
            the fault of a file that is no pack.
    """
    wanted = next((pin for pin in pins if pin.startswith(PACK_PIN)), "")
    if not wanted:
        await _refuse_unnamed(session, pins)
        return None
    document = await _served(connector, session) or await wheel()
    if document is None:
        raise DeliveredPackError("PACK_NOT_DELIVERED", "the release names a pack")
    if document_pin(document) != wanted:
        raise DeliveredPackError(
            "PACK_DIGEST_MISMATCH", "the pack is not the one of the release"
        )
    return pack_named(read_pack_document(document).pack, connector)


async def _refuse_unnamed(session: Any, pins: Collection[str]) -> None:
    """Refuse a pack that the server brings and its proven release does not name."""
    if pins and await _file(session) is not None:
        raise DeliveredPackError(
            "PACK_NOT_RECORDED", "the release does not name the pack that it brings"
        )


async def _served(connector: str, session: Any) -> bytes | None:
    """The document as the connector serves it; ``None`` when it gives nothing."""
    packed = await _file(session)
    if packed is None:
        logger.warning("%s does not give the pack of its release", connector)
        return None
    return read_pack_file(packed)


async def _file(session: Any) -> bytes | None:
    from mcp.shared.exceptions import MCPError

    try:
        packed: bytes = await session.read_resource_bytes(PACK_URI, MAX_FILE_BYTES)
    except (McpTransportError, MCPError) as fault:
        logger.debug("the server gives no pack: %s", fault)
        return None
    return packed
