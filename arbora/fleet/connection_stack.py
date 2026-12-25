"""The transports of one connection to a server, from their start to their end."""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator

from arbora.security.log_redaction import redact_for_log

__all__ = ["connection_stack"]

logger = logging.getLogger("mcp_multiplexer")

#: How long the end of one connection may take after its answer is there.
CLOSE_TIMEOUT_S = 5.0


@contextlib.asynccontextmanager
async def connection_stack(
    server_name: str,
) -> AsyncIterator[contextlib.AsyncExitStack]:
    """The transports of one connection; a failure to close them never hides an answer.

    A change that is done and then looks failed would be asked for again
    (ARBORA-FLEET-R021.5).
    """
    answered = False
    try:
        async with asyncio.timeout(None) as limit:
            async with contextlib.AsyncExitStack() as stack:
                yield stack
                answered = True
                loop = asyncio.get_running_loop()
                limit.reschedule(loop.time() + CLOSE_TIMEOUT_S)
    except Exception as exc:
        if not answered:
            raise
        logger.warning(
            "the connection to %s did not close cleanly after its answer: %s",
            server_name,
            redact_for_log(exc),
            exc_info=True,
        )
