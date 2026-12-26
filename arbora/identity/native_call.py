"""One call of the engine's identity operations, decoded by its generated validator."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from .engine import IdentityUnavailable, _shape

__all__ = ["identity_value"]


async def identity_value(
    client: Any, graph: str, operation: dict[str, Any], kind: str
) -> Any:
    """Use the owning generated validator, preserving raw response field types."""
    from medulla.generated.security import decode_identity, send_identity

    try:
        async with asyncio.timeout(1):
            response = await send_identity(client, {"op": operation}, graph)
            decode_identity(response)
        payload = response.payload
        _shape(payload, frozenset({"kind", "value"}), frozenset())
        if payload["kind"] != kind:
            raise IdentityUnavailable("identity response kind disagrees")
        return payload["value"]
    except PermissionError:
        raise
    except Exception:
        logging.getLogger(__name__).warning(
            "identity authority unavailable", exc_info=True
        )
        raise IdentityUnavailable("qualified identity operation unavailable") from None
