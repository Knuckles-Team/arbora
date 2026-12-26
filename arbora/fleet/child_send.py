"""The one line of arbora that asks a connected server to run a tool (ARBORA-FLEET-R101.60).

Each way to a tool has its own checks before it. What the deployment switched off is asked
once more here, directly before the call leaves, so a new way can not go past it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

__all__ = ["SWITCHED_OFF", "ToolSwitchedOff", "send_to_child"]

SWITCHED_OFF = "the deployment switched this tool off"


class ToolSwitchedOff(PermissionError):
    """Nothing was sent."""

    code = "PERMISSION_DENIED"

    def __init__(self) -> None:
        super().__init__(SWITCHED_OFF)


async def send_to_child(
    session: Any,
    tool: str,
    arguments: dict[str, Any],
    serves: Callable[[str], bool],
    **options: Any,
) -> Any:
    """What the server behind ``session`` answers to one call of ``tool``.

    ``serves`` says whether the deployment lets this server serve a tool, by the name that
    the server gives it.

    Raises:
        ToolSwitchedOff: it does not.
    """
    if not serves(tool):
        raise ToolSwitchedOff
    return await session.call_tool(tool, arguments, **options)
