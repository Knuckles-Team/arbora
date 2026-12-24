"""The read of one connector tool by a job of the process (ARBORA-OPS-R918.30).

A source sync, a foreign read and an access check run as many reads for one admitted job.
They need no plan and no journal, so they do not go through ``fleet.call``; for that they
may only read. The gateway judges the tool again at each call: a tool that is not a read, or
that asks a person, is refused before anything is sent.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from arbora.api.registry import Effect

__all__ = ["read_connector"]


async def read_connector(
    gateway: Any, caller: Any, server: str, tool: str, arguments: Mapping[str, Any]
) -> Any:
    """What a reading tool answered to ``caller``; any other tool is refused."""
    return await gateway.call(
        caller, server, tool, dict(arguments), expected_effect=Effect.READ
    )
