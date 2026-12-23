"""An unexpected fault leaves the A2A door with a code and a reference (ARBORA-A2A-R001).

The answer names nothing internal. The log has the same reference, the class and the
code of the fault and its place; the log of arbora redacts the text of every exception.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable
from contextlib import aclosing
from secrets import token_hex
from typing import Any

from fastapi import HTTPException
from fastapi.responses import JSONResponse

__all__ = ["answered_with_code", "frames_with_code"]

_LOGGED = "A2A request %s failed: %s code=%s"
logger = logging.getLogger(__name__)

_MESSAGE = (
    "Internal error: the request may or may not have taken effect; "
    "name the reference to the operator of this server"
)


def _kind(error: Exception) -> tuple[str, Any]:
    return type(error).__name__, getattr(error, "code", None)


def _public(request_id: Any, reference: str) -> dict[str, Any]:
    data = {"code": "INTERNAL", "request_id": reference}
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "error": {"code": -32603, "message": _MESSAGE, "data": data},
    }


async def answered_with_code(
    request_id: Any,
    answer: Awaitable[Any],
    *,
    refusals: tuple[type[Exception], ...] = (),
) -> Any:
    """The answer, or the error of a fault. The caller answers `refusals` itself."""
    answered: tuple[type[Exception], ...] = (HTTPException, *refusals)
    try:
        return await answer
    except answered:
        raise
    except Exception as error:
        reference = token_hex(12)
        logger.error(_LOGGED, reference, *_kind(error), exc_info=True)
        return JSONResponse(
            _public(request_id, reference),
            status_code=500,
            headers={"Cache-Control": "no-store"},
        )


async def frames_with_code(
    request_id: Any, frames: AsyncGenerator[bytes]
) -> AsyncIterator[bytes]:
    """The frames of one stream; a fault ends it with an error frame."""
    async with aclosing(frames):
        try:
            async for frame in frames:
                yield frame
        except Exception as error:
            reference = token_hex(12)
            logger.error(_LOGGED, reference, *_kind(error), exc_info=True)
            body = json.dumps(_public(request_id, reference), separators=(",", ":"))
            yield f"data: {body}\n\n".encode()
